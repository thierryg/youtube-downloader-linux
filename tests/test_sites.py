"""Sites autres que YouTube : reconnaissance des liens et tests fonctionnels de bout en bout.

Les tests fonctionnels passent par les vrais points d'entrée (``main`` en ligne de commande,
``GuiController`` des interfaces graphiques, ``Session``) ; seul yt-dlp est remplacé par un
faux qui « télécharge » des médias générés localement, donc aucun accès réseau.
Les tests marqués ``network`` interrogent les vrais sites : ``pytest -m network``.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

import pytest

import generic_video_downloader.core as gvd
from conftest import requires_ffmpeg
from test_pipeline import FakeDownloader, media  # noqa: F401 (fixture réutilisée)
from generic_video_downloader.core import Link, NonRetryableError, State, UrlParser


@pytest.fixture(autouse=True)
def _no_extra_domains():
    UrlParser.allow_domains([])
    yield
    UrlParser.allow_domains([])


# ═════════════════════════════════════════════════════════════════════════════
#  Reconnaissance des liens
# ═════════════════════════════════════════════════════════════════════════════
# Un lien de vidéo réaliste par site demandé : (URL, nom du site attendu).
SITE_URLS = [
    # généralistes
    ("https://www.dailymotion.com/video/x8j3k2l", "Dailymotion"),
    ("https://dai.ly/x8j3k2l", "Dailymotion"),
    ("https://vimeo.com/76979871", "Vimeo"),
    ("https://rumble.com/v4abcd-titre-de-la-video.html", "Rumble"),
    ("https://odysee.com/@chaine:1/video-titre:a", "Odysee"),
    ("https://www.twitch.tv/videos/1234567890", "Twitch"),
    ("https://kick.com/video/0c8e8b6f-1d2e-4a1b-9e7e-123456789abc", "Kick"),
    ("https://www.facebook.com/watch/?v=1234567890", "Facebook Watch"),
    ("https://fb.watch/abcDEF123/", "Facebook Watch"),
    ("https://www.tiktok.com/@compte/video/7300000000000000000", "TikTok"),
    ("https://www.instagram.com/reel/C1a2B3c4D5e/", "Instagram Reels"),
    ("https://x.com/compte/status/1700000000000000000", "X (Twitter)"),
    ("https://twitter.com/compte/status/1700000000000000000", "X (Twitter)"),
    # alternatives et indépendantes
    ("https://www.bitchute.com/video/AbCdEfGhIjKl/", "BitChute"),
    ("https://www.brighteon.com/0a1b2c3d-4e5f-6789-abcd-ef0123456789", "Brighteon"),
    ("https://freespeech.org/stories/une-emission/", "Free Speech TV"),
    ("https://archive.org/details/Popeye_forPresident", "Internet Archive"),
    ("https://ecole.thinkific.com/courses/take/cours/lessons/123-intro", "Thinkific"),
    # décentralisées
    ("https://framatube.org/w/kkGMgK9ZtnKfYAgnEtQxbv", "PeerTube"),
    ("https://watch.owncast.online/", None),                       # page d'accueil : pas une vidéo
    ("https://lvpr.tv/?v=abcd1234efgh5678", "Livepeer"),
    ("https://ipfs.io/ipfs/QmXoypizjW3WknFiJnKLwHCnL72vedxjQkDDP1mXWo6uco", "IPFS"),
    # documentaires et éducatif
    ("https://www.arte.tv/fr/videos/110342-000-A/le-titre/", "ARTE"),
    ("https://www.ted.com/talks/un_orateur_un_titre", "TED"),
    ("https://curiositystream.com/video/1234", "Curiosity Stream"),
    ("https://nebula.tv/videos/createur-titre-de-la-video", "Nebula"),
    ("https://www.france.tv/france-2/envoye-special/123456-emission.html", "France.tv"),
    # replay TV France
    ("https://www.france24.com/fr/vid%C3%A9o/20261201-un-reportage", "France 24"),
    ("https://www.tf1.fr/tf1/sept-a-huit/videos/reportage-123.html", "TF1+"),
    ("https://www.m6.fr/capital-p_1234/episode-123", "M6+"),
    ("https://www.lcp.fr/programmes/documentaire/123", "LCP"),
    ("https://www.publicsenat.fr/emission/un-debat-123", "Public Sénat"),
    ("https://www.lci.fr/replay/un-replay-123.html", "LCI"),
    ("https://www.bfmtv.com/mediaplayer/video/un-sujet-123.html", "BFMTV"),
    ("https://www.cnews.fr/emission/2026-12-01/une-emission-123", "CNEWS"),
    ("https://www.tv5mondeplus.com/fr/documentaires/un-doc-123", "TV5MONDE"),
    ("https://auvio.rtbf.be/media/un-reportage-123456", "RTBF Auvio"),
    # chaînes internationales
    ("https://www.bbc.co.uk/iplayer/episode/m000abcd/un-programme", "BBC / BBC iPlayer"),
    ("https://www.bbc.com/news/videos/c0abcdefgh", "BBC / BBC iPlayer"),
    ("https://www.dw.com/fr/un-reportage/video-12345678", "Deutsche Welle"),
    ("https://www.rte.ie/player/movie/un-film/123456", "RTÉ Player"),
    ("https://www.pbs.org/video/un-documentaire-abc123/", "PBS"),
    ("https://gem.cbc.ca/un-programme/s01e01", "CBC Gem"),
    ("https://www.aljazeera.com/program/witness/2026/12/1/un-doc", "Al Jazeera"),
    ("https://www.euronews.com/video/2026/12/01/un-sujet", "Euronews"),
    ("https://www3.nhk.or.jp/nhkworld/en/ondemand/video/1234567/", "NHK World"),
    ("https://www.trtworld.com/video/un-sujet/123", "TRT World"),
    ("https://www.cgtn.com/video/un-sujet", "CGTN"),
    ("https://abcnews.go.com/US/video/un-sujet-123456", "ABC News"),
    ("https://www.cbsnews.com/video/un-sujet/", "CBS News"),
    ("https://www.nbcnews.com/now/video/un-sujet-123456", "NBC News"),
    # documentaires, enquêtes et reportages
    ("https://www.ushuaiatv.fr/videos/un-doc", "Ushuaïa TV"),
    ("https://www.nationalgeographic.com/tv/shows/un-doc", "National Geographic"),
    ("https://www.discoveryplus.com/video/un-doc", "Discovery"),
    ("https://www.history.com/shows/un-doc/videos/episode-1", "History"),
    ("https://www.science-et-vie.com/videos/un-sujet", "Science & Vie"),
    ("https://www.lemonde.fr/videos/video/2026/12/01/un-sujet_123_1669088.html", "Le Monde"),
    ("https://www.brut.media/fr/news/un-sujet-1a2b3c", "Brut"),
    ("https://www.konbini.com/videos/un-sujet/", "Konbini"),
    ("https://www.mediapart.fr/journal/france/011226/une-enquete-video", "Mediapart"),
    ("https://www.blast-info.fr/emissions/2026/un-reportage-abc", "Blast"),
    ("https://www.thinkerview.com/un-entretien/", "Thinkerview"),
    ("https://elucid.media/politique/un-entretien-video", "Élucid"),
    # archives et plateformes publiques
    ("https://www.ina.fr/ina-eclaire-actu/video/caa123456/un-reportage", "INA"),
    ("https://www.cnc.fr/cinema/videos/un-film_123", "CNC"),
    ("https://www.openculture.com/2026/12/un-film.html", "Open Culture"),
    ("https://www.canal-u.tv/chaines/une-universite/un-cours", "Canal-U"),
]


@pytest.mark.parametrize("url,site", SITE_URLS, ids=[u for u, _ in SITE_URLS])
def test_every_requested_site_is_recognised(url: str, site: str | None) -> None:
    link = UrlParser.parse(url)
    if site is None:
        assert link is None
        return
    assert link is not None, f"lien refusé : {url}"
    assert link.site == site
    assert re.fullmatch(r"[a-z0-9]+-[0-9a-f]{12}", link.key)     # clé utilisable comme nom de dossier
    assert link.url.startswith("https://")


def test_every_registered_site_has_a_test_url() -> None:
    """Garde-fou : un site ajouté à SITES doit être couvert par SITE_URLS."""
    tested = {s for _, s in SITE_URLS if s}
    missing = {s.name for s in gvd.SITES if s.key not in ("youtube", "owncast", "mediagoblin", "funkwhale")}
    assert missing <= tested, sorted(missing - tested)


def test_site_keys_are_unique() -> None:
    keys = [s.key for s in gvd.SITES]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("url", [
    "https://example.com/video/1",                          # domaine non autorisé
    "https://www.arte.tv/",                                 # page d'accueil
    "https://vimeo.com",
    "https://www.youtube.com/channel/UCxyz",                # chaîne YouTube
    "https://www.youtube.com/playlist?list=PL123",          # playlist YouTube
    "https://notvimeo.com/123",                             # suffixe trompeur
    "https://vimeo.com.evil.example/123",                   # domaine piège
    "https://tube.exemple.org/w/p/kkGMgK9ZtnKfYAgnEtQxbv",  # playlist PeerTube
    "https://tube.exemple.org/a/compte/videos",             # page PeerTube sans vidéo
])
def test_rejected_urls(url: str) -> None:
    assert UrlParser.parse(url) is None


def test_peertube_on_any_instance() -> None:
    a = UrlParser.parse("https://tube.exemple.org/w/kkGMgK9ZtnKfYAgnEtQxbv")
    b = UrlParser.parse("https://video.autre.net/videos/watch/9c9de5e8-0a1e-484a-b099-e80766180a6d")
    assert a and b and a.key.startswith("peertube-") and b.key.startswith("peertube-")


def test_ipfs_on_any_gateway() -> None:
    link = UrlParser.parse("https://passerelle.exemple/ipfs/QmXoypizjW3WknFiJnKLwHCnL72vedxjQkDDP1mXWo6uco")
    assert link and link.key.startswith("ipfs-")


def test_cleaning_removes_tracking_and_fragment() -> None:
    link = UrlParser.parse("https://WWW.Arte.tv/fr/videos/110342-000-A/titre/?utm_source=x&fbclid=y&lang=fr#t=30")
    assert link and link.url == "https://www.arte.tv/fr/videos/110342-000-A/titre/?lang=fr"


def test_trailing_punctuation_from_chat() -> None:
    link = UrlParser.parse("https://www.arte.tv/fr/videos/110342-000-A/).")
    assert link and link.url == "https://www.arte.tv/fr/videos/110342-000-A/"


@pytest.mark.parametrize("url,expected", [
    ("https://vimeo.com/76979871", "https://player.vimeo.com/video/76979871"),
    ("https://www.vimeo.com/76979871?utm_source=x", "https://player.vimeo.com/video/76979871"),
    ("https://vimeo.com/76979871/0a1b2c3d4e", "https://player.vimeo.com/video/76979871?h=0a1b2c3d4e"),
    ("https://player.vimeo.com/video/76979871", "https://player.vimeo.com/video/76979871"),
    ("https://vimeo.com/channels/staffpicks/76979871", "https://vimeo.com/channels/staffpicks/76979871"),
])
def test_vimeo_pages_use_the_public_player(url: str, expected: str) -> None:
    """Les pages vimeo.com/<id> exigent un compte dans yt-dlp ; le lecteur public non."""
    link = UrlParser.parse(url)
    assert link and link.url == expected and link.site == "Vimeo"


def test_vimeo_page_and_player_are_the_same_video() -> None:
    assert len(UrlParser.extract("https://vimeo.com/76979871 https://player.vimeo.com/video/76979871")) == 1


def test_duplicates_across_tracking_variants() -> None:
    text = ("https://vimeo.com/76979871 https://vimeo.com/76979871?utm_source=mail "
            "https://vimeo.com/76979871#t=10 (https://vimeo.com/76979871).")
    assert len(UrlParser.extract(text)) == 1


def test_youtube_ids_unchanged() -> None:
    """Compatibilité : les clés YouTube restent l'identifiant natif (archives existantes valides)."""
    assert UrlParser.extract("https://youtu.be/AAAAAAAAAAA") == [
        Link("AAAAAAAAAAA", "https://www.youtube.com/watch?v=AAAAAAAAAAA", "YouTube")]
    assert UrlParser.as_link("BBBBBBBBBBB").url == "https://www.youtube.com/watch?v=BBBBBBBBBBB"


def test_allow_domain_for_self_hosted() -> None:
    url = "https://live.exemple.org/video/42"
    assert UrlParser.parse(url) is None
    UrlParser.allow_domains(["https://www.Exemple.org/", "exemple.org"])
    assert UrlParser.extra_domains == ("exemple.org",)
    link = UrlParser.parse(url)
    assert link and link.key.startswith("web-") and link.site == "live.exemple.org"


def test_mixed_chat_keeps_order() -> None:
    chat = """[10:02] Marie : regarde https://www.arte.tv/fr/videos/110342-000-A/le-titre/
    [10:03] Paul : et celle-ci https://youtu.be/AAAAAAAAAAA, puis https://vimeo.com/76979871 !
    [10:04] Marie : pub https://example.com/promo — et https://www.ina.fr/ina-eclaire-actu/video/caa1/x"""
    assert [ln.site for ln in UrlParser.extract(chat)] == ["ARTE", "YouTube", "Vimeo", "INA"]


@pytest.mark.parametrize("message", [
    "This video is DRM protected",
    "The uploader has not made this video available in your country",
    "This video is not available from your location due to geo restriction",
    "The web client only works when logged-in. Use --cookies",
])
def test_drm_and_geoblocking_are_not_retried(message: str) -> None:
    d = object.__new__(gvd.Downloader)          # sans importer yt-dlp
    d.cancel = threading.Event()
    assert isinstance(d._wrap(Exception(f"ERROR: [Site] 123: {message}")), NonRetryableError)


# ═════════════════════════════════════════════════════════════════════════════
#  Tests fonctionnels (bout en bout, yt-dlp simulé)
# ═════════════════════════════════════════════════════════════════════════════
MIXED_LINKS = """\
# Liens de plusieurs sites, comme dans un links.txt réel
https://www.youtube.com/watch?v=AAAAAAAAAAA
https://vimeo.com/76979871?utm_source=newsletter
https://www.arte.tv/fr/videos/110342-000-A/le-titre/
https://www.france.tv/france-2/envoye-special/123456-emission.html
https://framatube.org/w/kkGMgK9ZtnKfYAgnEtQxbv
https://www.dailymotion.com/video/x8j3k2l
https://example.com/pas-une-video
https://vimeo.com/76979871
"""


class SiteFakeDownloader(FakeDownloader):
    """Faux yt-dlp qui répond selon l'URL complète (pas seulement un identifiant YouTube)."""

    def __init__(self, media: dict[str, Path], failing: dict[str, str] | None = None, delay: float = 0.0):
        super().__init__(media, delay=delay)
        self.failing = failing or {}
        self.resolved: list[str] = []

    def resolve(self, url: str) -> dict:
        self.resolved.append(url)
        for needle, msg in self.failing.items():
            if needle in url:
                raise NonRetryableError(msg)
        link = UrlParser.parse(url)
        assert link is not None, f"le pipeline a reçu une URL non reconnue : {url}"
        site_id = re.sub(r"\W+", "_", url.rsplit("/", 2)[-2] if url.endswith("/") else url.rsplit("/", 1)[-1])
        return {"id": site_id[:40], "title": f"{link.site} - Vidéo {site_id[:20]}", "duration": 3,
                "webpage_url": url, "extractor_key": link.site}


def _wait(predicate, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "délai dépassé"
        time.sleep(0.05)


def _session(tmp_path: Path, fake: SiteFakeDownloader, text: str, **settings: Any) -> gvd.Session:
    s = gvd.Settings(output_dir=tmp_path, **settings)
    return gvd.Session(s, UrlParser.extract(text), retries=0, downloader_factory=fake)


@requires_ffmpeg
def test_functional_mixed_sites_audio_then_rerun(tmp_path: Path, media) -> None:  # noqa: F811
    fake = SiteFakeDownloader(media)
    session = _session(tmp_path, fake, MIXED_LINKS, mode="audio", audio_format="mp3")
    tracks = session.store.snapshot()
    assert [t.url for t in tracks] == [
        "https://www.youtube.com/watch?v=AAAAAAAAAAA",
        "https://player.vimeo.com/video/76979871",                     # lecteur public, doublons fusionnés
        "https://www.arte.tv/fr/videos/110342-000-A/le-titre/",
        "https://www.france.tv/france-2/envoye-special/123456-emission.html",
        "https://framatube.org/w/kkGMgK9ZtnKfYAgnEtQxbv",
        "https://www.dailymotion.com/video/x8j3k2l",
    ]
    session.manager.start()
    _wait(lambda: session.manager.finished)
    session.manager.shutdown()

    tracks = session.store.snapshot()
    assert [t.state for t in tracks] == [State.DONE] * 6, [(t.url, t.message) for t in tracks]
    names = sorted(p.name for t in tracks for p in t.outputs)
    assert len(names) == 6 and all(n.endswith(".mp3") for n in names)
    assert any(n.startswith("ARTE - Vidéo") for n in names)
    assert all((tmp_path / n).stat().st_size > 0 for n in names)
    assert not (tmp_path / ".generic-video-downloader-tmp").exists()

    archive = json.loads((tmp_path / ".generic-video-downloader-archive.json").read_text(encoding="utf-8"))
    assert {k.split(":")[0] for k in archive} == {t.video_id for t in tracks}

    # Relance avec les mêmes liens (variantes de suivi comprises) : tout est sauté.
    fake2 = SiteFakeDownloader(media)
    again = _session(tmp_path, fake2, MIXED_LINKS + "\nhttps://vimeo.com/76979871#t=5\n", mode="audio")
    again.manager.start()
    _wait(lambda: again.manager.finished)
    again.manager.shutdown()
    assert {t.state for t in again.store.snapshot()} == {State.SKIPPED}
    assert fake2.resolved == [] and fake2.fetches == []


@requires_ffmpeg
def test_functional_video_mode_and_site_errors(tmp_path: Path, media) -> None:  # noqa: F811
    fake = SiteFakeDownloader(media, failing={"tf1.fr": "This video is DRM protected",
                                              "bbc.co.uk": "not available from your location"})
    text = ("https://www.ted.com/talks/un_orateur_un_titre\n"
            "https://www.tf1.fr/tf1/sept-a-huit/videos/reportage-123.html\n"
            "https://www.bbc.co.uk/iplayer/episode/m000abcd/un-programme\n")
    session = _session(tmp_path, fake, text, mode="video", video_format="mp4")
    session.manager.start()
    _wait(lambda: session.manager.finished)
    session.manager.shutdown()
    ted, tf1, bbc = session.store.snapshot()
    assert ted.state is State.DONE and ted.outputs[0].suffix == ".mp4"
    assert tf1.state is State.FAILED and "DRM" in tf1.message
    assert bbc.state is State.FAILED and "location" in bbc.message
    assert fake.resolved.count("https://www.tf1.fr/tf1/sept-a-huit/videos/reportage-123.html") == 1  # pas de reprise


@requires_ffmpeg
def test_functional_gui_controller_mixed_sites(tmp_path: Path, media) -> None:  # noqa: F811
    fake = SiteFakeDownloader(media)
    c = gvd.GuiController(gvd.Settings(output_dir=tmp_path), "", downloader_factory=fake)
    assert c.count_links(MIXED_LINKS) == 6
    ok, msg = c.start(gvd.Settings(output_dir=tmp_path, mode="audio", audio_format="m4a"), MIXED_LINKS)
    assert ok and msg.startswith("6 vidéos"), msg
    _wait(lambda: c.finished)
    assert c.poll_finished_once()
    assert [t.state for t in c.snapshot()] == [State.DONE] * 6
    assert "✔ 6 terminées" in c.status_text()
    c.shutdown()


def test_functional_gui_controller_rejects_unknown_sites(tmp_path: Path) -> None:
    c = gvd.GuiController(gvd.Settings(output_dir=tmp_path), "")
    ok, msg = c.start(gvd.Settings(output_dir=tmp_path), "https://example.com/video/1")
    assert not ok and "--sites" in msg


# ── Ligne de commande réelle (main), sans réseau ─────────────────────────────
@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch, media):  # noqa: F811
    """main() avec dépendances supposées présentes et yt-dlp simulé."""
    fake = SiteFakeDownloader(media)
    monkeypatch.setattr(gvd.DependencyManager, "ensure", lambda self: None)
    monkeypatch.setattr(gvd, "Downloader", fake)
    monkeypatch.setattr(gvd.Ansi, "enabled", False)
    return fake


@requires_ffmpeg
def test_functional_cli_links_file(tmp_path: Path, cli, capsys) -> None:
    links = tmp_path / "liens.txt"
    links.write_text(MIXED_LINKS, encoding="utf-8")
    out = tmp_path / "sortie"
    rc = gvd.main(["--ui", "plain", "--no-wizard", "--no-color", "-m", "audio", "-a", "opus",
                      "-f", str(links), "-o", str(out)])
    text = capsys.readouterr().out
    assert rc == gvd.EXIT_OK, text
    assert "6 vidéos" in text and "6 réussies" in text
    assert len(list(out.glob("*.opus"))) == 6


@requires_ffmpeg
def test_functional_cli_allow_domain(tmp_path: Path, cli, capsys) -> None:
    url = "https://live.mon-owncast.example/video/42"
    rc = gvd.main(["--ui", "plain", "--no-wizard", "-m", "audio", "-o", str(tmp_path), url])
    cap = capsys.readouterr()
    assert rc == gvd.EXIT_USAGE and "Aucune URL vidéo reconnue" in cap.out + cap.err
    rc = gvd.main(["--ui", "plain", "--no-wizard", "-m", "audio", "-o", str(tmp_path),
                      "--allow-domain", "mon-owncast.example", url])
    assert rc == gvd.EXIT_OK, capsys.readouterr().out
    assert cli.resolved == [url]


def test_functional_cli_lists_sites(cli, capsys) -> None:
    assert gvd.main(["--sites", "--allow-domain", "tube.exemple.org"]) == gvd.EXIT_OK
    text = capsys.readouterr().out
    for expected in ("Replay TV France", "Chaînes internationales", "ARTE", "Public Sénat", "PBS",
                     "Thinkerview", "INA", "PeerTube", "tube.exemple.org", "DRM"):
        assert expected in text


# ═════════════════════════════════════════════════════════════════════════════
#  Réseau (optionnel) : vrais sites via yt-dlp
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.network
@pytest.mark.parametrize("url", [
    "https://vimeo.com/76979871",
    "https://www.dailymotion.com/video/x5kesuj",
    "https://archive.org/details/Popeye_forPresident",
])
def test_real_site_resolve(cancel, url: str) -> None:
    pytest.importorskip("yt_dlp")
    link = UrlParser.parse(url)
    assert link is not None
    info: dict[str, Any] = gvd.Downloader(cancel).resolve(link.url)
    assert info.get("title")


# ── Renommage ytgrab → generic-video-downloader ──────────────────────────────
@requires_ffmpeg
def test_functional_legacy_archive_is_reused(tmp_path: Path, media) -> None:  # noqa: F811
    """Une archive créée sous l'ancien nom (.ytgrab-archive.json) évite toujours les retéléchargements."""
    (tmp_path / "Ancien.mp3").write_bytes(b"x")
    (tmp_path / ".ytgrab-archive.json").write_text(json.dumps({"AAAAAAAAAAA:mp3": "Ancien.mp3"}), encoding="utf-8")
    fake = SiteFakeDownloader(media)
    session = _session(tmp_path, fake, "https://youtu.be/AAAAAAAAAAA https://vimeo.com/76979871", mode="audio")
    session.manager.start()
    _wait(lambda: session.manager.finished)
    session.manager.shutdown()
    old, new = session.store.snapshot()
    assert old.state is State.SKIPPED and new.state is State.DONE
    data = json.loads((tmp_path / f".{gvd.APP_NAME}-archive.json").read_text(encoding="utf-8"))
    assert "AAAAAAAAAAA:mp3" in data and len(data) == 2      # migrée vers le nouveau fichier
