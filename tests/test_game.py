"""Unit tests for GameManager and PlayerStore."""

from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

from spotishuffle.game import GameManager, PlayerStore, is_song_guess_correct
from spotishuffle.spotify_client import Song


def _make_song(idx: int, player: str = "Alice", uri: str | None = None) -> Song:
    return Song(
        player=player,
        title=f"Track {idx}",
        artist=f"Artist {idx}",
        uri=uri or f"spotify:track:{idx}",
        image=f"https://example.com/{idx}.jpg",
        duration_ms=180_000,
    )


class TestGameManager(unittest.TestCase):
    def test_start_new_game_resets_previous_scores_and_state(self) -> None:
        gm = GameManager(rng=random.Random(42))
        gm.start_new_game({"Alice": "url1"}, [_make_song(1, "Alice")])
        gm.update_score("Alice", 5)
        gm.advance()

        gm.start_new_game({"Bob": "url2"}, [_make_song(2, "Bob")])

        self.assertEqual(gm.scores, {"Bob": 0})
        self.assertEqual(gm.player_names, ["Bob"])
        self.assertEqual(gm.current_index, 0)
        self.assertEqual(gm.last_queued_index, -1)

    def test_navigation_advance_previous_jump(self) -> None:
        gm = GameManager(rng=random.Random(1))
        songs = [_make_song(1), _make_song(2), _make_song(3)]
        gm.start_new_game({"Alice": "url1"}, songs)

        first = gm.get_current_payload()
        self.assertFalse(first["finished"])
        self.assertEqual(first["index"], 1)
        self.assertFalse(first["has_previous"])

        second = gm.advance()
        self.assertEqual(second["index"], 2)
        self.assertTrue(second["has_previous"])

        back = gm.previous()
        self.assertEqual(back["index"], 1)

        jumped = gm.jump_to(2)
        self.assertEqual(jumped["index"], 3)
        self.assertIsNone(jumped["next_uri"])

        end = gm.advance()
        self.assertTrue(end["finished"])

    def test_find_playing_index_prefers_closest_match(self) -> None:
        gm = GameManager(rng=random.Random(0))
        s1 = _make_song(1, uri="spotify:track:dup")
        s2 = _make_song(2, uri="spotify:track:other")
        s3 = _make_song(3, uri="spotify:track:dup")
        # Bypass shuffle determinism check by inspecting internal order after start
        gm.start_new_game({"Alice": "url"}, [s1, s2, s3])
        gm._songs = [s1, s2, s3]
        gm._current_index = 2

        self.assertEqual(gm.find_playing_index("spotify:track:dup"), 2)
        gm._current_index = 0
        self.assertEqual(gm.find_playing_index("spotify:track:dup"), 0)
        self.assertEqual(gm.find_playing_index("spotify:track:missing"), -1)

    def test_multiplayer_join_locked_vote_and_speed_scoring(self) -> None:
        now = [100.0]
        gm = GameManager(rng=random.Random(1), clock=lambda: now[0], scoring_window_seconds=30.0)
        gm.start_new_game(
            {"Alice": "u1", "Bob": "u2", "Cara": "u3"},
            [_make_song(1, "Alice"), _make_song(2, "Bob")],
        )
        code = gm.room_code
        self.assertEqual(len(code), 4)
        # Ensure first song is owned by Alice for deterministic check
        gm._songs[0] = _make_song(1, "Alice")

        # Unknown player rejected
        payload, err = gm.join_player(code, "Stranger")
        self.assertIsNone(payload)
        self.assertIn("Only players", err)

        # Alice & Bob & Cara join
        alice, err = gm.join_player(code, "Alice")
        self.assertIsNone(err)
        bob, err = gm.join_player(code, "Bob")
        self.assertIsNone(err)
        cara, err = gm.join_player(code, "Cara")
        self.assertIsNone(err)

        # Another device cannot claim Alice's seat
        dup, err = gm.join_player(code, "Alice")
        self.assertIsNone(dup)
        self.assertIn("already joined", err)

        # Same token reconnects cleanly
        reconn, err = gm.join_player(code, "Alice", existing_token=alice["token"])
        self.assertIsNone(err)
        self.assertEqual(reconn["token"], alice["token"])

        # Alice votes correctly at t+3s, Bob votes correctly at t+15s, Cara votes wrong at t+2s
        now[0] = 102.0
        _, err = gm.submit_vote(code, cara["token"], "Bob")
        self.assertIsNone(err)

        now[0] = 103.0
        _, err = gm.submit_vote(code, alice["token"], "Alice")
        self.assertIsNone(err)

        # Locked vote cannot be changed
        _, err = gm.submit_vote(code, alice["token"], "Bob")
        self.assertIn("already locked", err)

        now[0] = 115.0
        _, err = gm.submit_vote(code, bob["token"], "Alice")
        self.assertIsNone(err)

        # Before reveal, owner is hidden from player state
        p_state, err = gm.get_player_state(code, alice["token"])
        self.assertIsNone(err)
        self.assertFalse(p_state["revealed"])
        self.assertNotIn("owner", p_state)

        # Reveal awards speed-based points (Alice faster than Bob, Cara gets 0)
        res = gm.reveal_round()
        self.assertEqual(res["owner"], "Alice")
        self.assertGreater(res["scores"]["Alice"], res["scores"]["Bob"])
        self.assertEqual(res["scores"]["Bob"], 600)  # 200 + 800 * (1 - 15/30)
        self.assertEqual(res["scores"]["Cara"], 0)

        # Reveal is idempotent (calling twice does not double points)
        res2 = gm.reveal_round()
        self.assertEqual(res2["scores"], res["scores"])

        # Advancing resets round votes & revealed flag
        gm.advance()
        host_mp = gm.get_host_round_state()
        self.assertFalse(host_mp["revealed"])
        self.assertEqual(host_mp["voted_players"], [])

    def test_song_fuzzy_matching(self) -> None:
        self.assertTrue(is_song_guess_correct("Bohemian Rhapsody", "Bohemian Rhapsody - Remastered 2011"))
        self.assertTrue(is_song_guess_correct("bohemian rapsody", "Bohemian Rhapsody"))
        self.assertTrue(is_song_guess_correct("la boheme", "La Bohème (feat. Someone)"))
        self.assertFalse(is_song_guess_correct("Yesterday", "Bohemian Rhapsody"))

    def test_dual_mode_hides_song_and_scores_both_independently(self) -> None:
        now = [100.0]
        gm = GameManager(rng=random.Random(1), clock=lambda: now[0], scoring_window_seconds=30.0)
        songs = [
            Song(player="Alice", title="Bohemian Rhapsody", artist="Queen", uri="spotify:track:1", image="https://img/1.jpg", duration_ms=354_000),
            Song(player="Bob", title="Imagine", artist="John Lennon", uri="spotify:track:2", duration_ms=180_000),
            Song(player="Alice", title="Hotel California", artist="Eagles", uri="spotify:track:3", duration_ms=390_000),
            Song(player="Bob", title="Billie Jean", artist="Michael Jackson", uri="spotify:track:4", duration_ms=294_000),
            Song(player="Alice", title="Smells Like Teen Spirit", artist="Nirvana", uri="spotify:track:5", duration_ms=301_000),
        ]
        gm.start_new_game(
            {"Alice": "u1", "Bob": "u2"},
            songs,
            guess_owner=True,
            guess_song=True,
            song_mode="title_only",
        )
        code = gm.room_code
        self.assertEqual(gm.mode_label, "Owner + Title")

        current_song = gm.get_current_song()
        assert current_song is not None

        # Host & player payloads hide title/artist/image before reveal
        host_cur = gm.get_current_payload()
        self.assertIsNone(host_cur["title"])
        self.assertIsNone(host_cur["artist"])
        self.assertIsNone(host_cur["image"])

        bob, err = gm.join_player(code, "Bob")
        self.assertIsNone(err)
        p_pre, _ = gm.get_player_state(code, bob["token"])
        self.assertIsNone(p_pre["title"])
        self.assertEqual(len(p_pre["song_options"]), 4)
        self.assertIn(current_song.title, p_pre["song_options"])

        # Invalid choice rejected
        _, err = gm.submit_vote(code, bob["token"], "Not In Options", guess_type="song")
        self.assertIn("Invalid song choice", err)

        # Bob guesses song fast (t+3s) and owner later (t+15s)
        now[0] = 103.0
        _, err = gm.submit_vote(code, bob["token"], current_song.title, guess_type="song")
        self.assertIsNone(err)

        now[0] = 115.0
        _, err = gm.submit_vote(code, bob["token"], current_song.player, guess_type="owner")
        self.assertIsNone(err)

        # Reveal awards both independent speed scores (920 + 600 = 1520)
        rev = gm.reveal_round()
        self.assertEqual(rev["title"], current_song.title)
        self.assertEqual(rev["owner"], current_song.player)
        self.assertEqual(rev["scores"]["Bob"], 920 + 600)

        p_post, _ = gm.get_player_state(code, bob["token"])
        self.assertEqual(p_post["title"], current_song.title)
        self.assertTrue(p_post["my_song_correct"])
        self.assertTrue(p_post["my_owner_correct"])
        self.assertEqual(p_post["my_points_earned"], 1520)

    def test_majority_skip_advances_song(self) -> None:
        gm = GameManager(rng=random.Random(2))
        gm.start_new_game(
            {"Alice": "u1", "Bob": "u2", "Cara": "u3"},
            [_make_song(1, "Alice"), _make_song(2, "Bob")],
        )
        code = gm.room_code
        alice, _ = gm.join_player(code, "Alice")
        bob, _ = gm.join_player(code, "Bob")
        gm.join_player(code, "Cara")

        # 3 joined -> majority is 2; skip is blocked before reveal
        res_early, err_early = gm.vote_skip(code, alice["token"], expected_index=0)
        self.assertIsNone(res_early)
        self.assertIn("after the reveal", err_early)

        gm.reveal_round()

        res1, err = gm.vote_skip(code, alice["token"], expected_index=0)
        self.assertIsNone(err)
        self.assertFalse(res1["skipped"])
        self.assertEqual(res1["skip_votes"], 1)
        self.assertEqual(res1["skip_needed"], 2)
        self.assertEqual(gm.current_index, 0)

        # Duplicate vote by Alice does not count twice
        res1_dup, _ = gm.vote_skip(code, alice["token"], expected_index=0)
        self.assertFalse(res1_dup["skipped"])
        self.assertEqual(res1_dup["skip_votes"], 1)

        # Second player votes skip -> advances immediately to index 1
        res2, err = gm.vote_skip(code, bob["token"], expected_index=0)
        self.assertIsNone(err)
        self.assertTrue(res2["skipped"])
        self.assertEqual(gm.current_index, 1)

        # Stale advance with expected_index=0 does NOT double-skip
        gm.advance(expected_index=0)
        self.assertEqual(gm.current_index, 1)

        # Late/stale skip vote from round 0 by Cara is ignored and does NOT spill into round 1
        cara, _ = gm.join_player(code, "Cara", existing_token=gm._joined_by_player["Cara"])
        gm.reveal_round()
        res_stale, err = gm.vote_skip(code, cara["token"], expected_index=0)
        self.assertIsNone(err)
        self.assertFalse(res_stale["skipped"])
        self.assertTrue(res_stale["stale"])
        self.assertEqual(gm.current_index, 1)
        self.assertEqual(gm.get_host_round_state()["skip_votes"], 0)

    def test_song_modes_artist_only_combined_and_separate(self) -> None:
        now = [100.0]
        songs = [
            Song(player="Alice", title="Track 1", artist="Artist 1", uri="spotify:track:1", duration_ms=100_000),
            Song(player="Bob", title="Track 2", artist="Artist 2", uri="spotify:track:2", duration_ms=100_000),
            Song(player="Alice", title="Track 3", artist="Artist 3", uri="spotify:track:3", duration_ms=100_000),
            Song(player="Bob", title="Track 4", artist="Artist 4", uri="spotify:track:4", duration_ms=100_000),
        ]

        # 1. both_separate: independent title + artist 4-choice grids
        gm = GameManager(rng=random.Random(3), clock=lambda: now[0], scoring_window_seconds=30.0)
        gm.start_new_game({"Alice": "u1"}, songs, guess_owner=False, guess_song=True, song_mode="both_separate")
        cur = gm.get_current_song()
        assert cur is not None
        alice, _ = gm.join_player(gm.room_code, "Alice")
        state, _ = gm.get_player_state(gm.room_code, alice["token"])
        self.assertTrue(state["has_song_choice"])
        self.assertTrue(state["has_artist_choice"])
        self.assertEqual(len(state["song_options"]), 4)
        self.assertEqual(len(state["artist_options"]), 4)

        _, err = gm.submit_vote(gm.room_code, alice["token"], cur.title, guess_type="song")
        self.assertIsNone(err)
        _, err = gm.submit_vote(gm.room_code, alice["token"], cur.artist, guess_type="artist")
        self.assertIsNone(err)
        rev = gm.reveal_round()
        self.assertEqual(rev["scores"]["Alice"], 2000)

        # 2. artist_only
        gm2 = GameManager(rng=random.Random(3), clock=lambda: now[0], scoring_window_seconds=30.0)
        gm2.start_new_game({"Alice": "u1"}, songs, guess_owner=False, guess_song=True, song_mode="artist_only")
        cur2 = gm2.get_current_song()
        assert cur2 is not None
        a2, _ = gm2.join_player(gm2.room_code, "Alice")
        st2, _ = gm2.get_player_state(gm2.room_code, a2["token"])
        self.assertFalse(st2["has_song_choice"])
        self.assertTrue(st2["has_artist_choice"])
        _, err = gm2.submit_vote(gm2.room_code, a2["token"], cur2.artist, guess_type="artist")
        self.assertIsNone(err)
        self.assertEqual(gm2.reveal_round()["scores"]["Alice"], 1000)

        # 3. both_combined
        gm3 = GameManager(rng=random.Random(3), clock=lambda: now[0], scoring_window_seconds=30.0)
        gm3.start_new_game({"Alice": "u1"}, songs, guess_owner=False, guess_song=True, song_mode="both_combined")
        cur3 = gm3.get_current_song()
        assert cur3 is not None
        a3, _ = gm3.join_player(gm3.room_code, "Alice")
        st3, _ = gm3.get_player_state(gm3.room_code, a3["token"])
        self.assertTrue(st3["has_song_choice"])
        self.assertFalse(st3["has_artist_choice"])
        expected_combined = f"{cur3.title} — {cur3.artist}"
        self.assertIn(expected_combined, st3["song_options"])
        _, err = gm3.submit_vote(gm3.room_code, a3["token"], expected_combined, guess_type="song")
        self.assertIsNone(err)
        self.assertEqual(gm3.reveal_round()["scores"]["Alice"], 1000)

    def test_duplicate_tracks_merge_owners_and_accept_both_votes(self) -> None:
        now = [100.0]
        gm = GameManager(rng=random.Random(1), clock=lambda: now[0], scoring_window_seconds=30.0)
        shared_a = _make_song(1, player="Alice", uri="spotify:track:shared")
        shared_b = _make_song(1, player="Bob", uri="spotify:track:shared")
        gm.start_new_game({"Alice": "u1", "Bob": "u2", "Cara": "u3"}, [shared_a, shared_b])

        # Merged into 1 track with both owners
        self.assertEqual(gm.get_current_payload()["total"], 1)
        song = gm.get_current_song()
        assert song is not None
        self.assertEqual(song.owners, ("Alice", "Bob"))
        self.assertEqual(song.player, "Alice & Bob")

        alice, _ = gm.join_player(gm.room_code, "Alice")
        bob, _ = gm.join_player(gm.room_code, "Bob")
        cara, _ = gm.join_player(gm.room_code, "Cara")

        gm.submit_vote(gm.room_code, alice["token"], "Alice", guess_type="owner")
        gm.submit_vote(gm.room_code, bob["token"], "Bob", guess_type="owner")
        gm.submit_vote(gm.room_code, cara["token"], "Cara", guess_type="owner")

        rev = gm.reveal_round()
        self.assertEqual(rev["owners"], ["Alice", "Bob"])
        self.assertEqual(rev["scores"]["Alice"], 1000)
        self.assertEqual(rev["scores"]["Bob"], 1000)
        self.assertEqual(rev["scores"]["Cara"], 0)

    def test_songs_per_player_limit(self) -> None:
        alice_songs = [_make_song(i, player="Alice", uri=f"spotify:track:a{i}") for i in range(25)]
        bob_songs = [_make_song(i, player="Bob", uri=f"spotify:track:b{i}") for i in range(20)]

        gm = GameManager(rng=random.Random(10))
        gm.start_new_game(
            {"Alice": "u1", "Bob": "u2"},
            alice_songs + bob_songs,
            songs_per_player=15,
        )
        self.assertEqual(gm.get_current_payload()["total"], 30)
        alice_count = sum(1 for s in gm._songs if "Alice" in s.owners)
        bob_count = sum(1 for s in gm._songs if "Bob" in s.owners)
        self.assertEqual(alice_count, 15)
        self.assertEqual(bob_count, 15)

        # None / 0 includes all tracks
        gm.start_new_game(
            {"Alice": "u1", "Bob": "u2"},
            alice_songs + bob_songs,
            songs_per_player=None,
        )
        self.assertEqual(gm.get_current_payload()["total"], 45)

    def test_sample_songs_diversifies_artists(self) -> None:
        # 25 tracks by the same artist + 15 tracks by distinct artists -> max 1 per artist when sampling 15
        heavy_artist = [
            Song(player="Alice", title=f"Hit {i}", artist="Daft Punk", uri=f"spotify:track:dp{i}")
            for i in range(25)
        ]
        other_artists = [
            Song(player="Alice", title=f"Other {i}", artist=f"Artist {i}", uri=f"spotify:track:ot{i}")
            for i in range(15)
        ]

        gm = GameManager(rng=random.Random(42))
        gm.start_new_game({"Alice": "u1"}, heavy_artist + other_artists, songs_per_player=15)
        self.assertEqual(len(gm._songs), 15)
        daft_punk_count = sum(1 for s in gm._songs if s.artist == "Daft Punk")
        self.assertLessEqual(daft_punk_count, 1)

        # When fewer distinct artists exist than songs_per_player, fills evenly up to limit
        two_artists = [
            Song(player="Bob", title=f"A{i}", artist="Artist A", uri=f"spotify:track:aa{i}")
            for i in range(12)
        ] + [
            Song(player="Bob", title=f"B{i}", artist="Artist B", uri=f"spotify:track:bb{i}")
            for i in range(8)
        ]
        gm.start_new_game({"Bob": "u2"}, two_artists, songs_per_player=10)
        self.assertEqual(len(gm._songs), 10)
        count_a = sum(1 for s in gm._songs if s.artist == "Artist A")
        count_b = sum(1 for s in gm._songs if s.artist == "Artist B")
        self.assertEqual(count_a, 5)
        self.assertEqual(count_b, 5)

    def test_distractors_use_full_unsampled_playlist_pool(self) -> None:
        # 20 distinct songs/artists in playlist, but only 1 song sampled to play
        playlist = [
            Song(
                player="Alice",
                title=f"Track {i}",
                artist=f"Band {i}",
                uri=f"spotify:track:pool{i}",
            )
            for i in range(20)
        ]
        gm = GameManager(rng=random.Random(5))
        gm.start_new_game(
            {"Alice": "u1"},
            playlist,
            guess_owner=False,
            guess_song=True,
            song_mode="both_separate",
            songs_per_player=1,
        )
        # Only 1 track will be played, yet 4 distinct title & artist choices are offered from the full pool
        self.assertEqual(len(gm._songs), 1)
        joined, _ = gm.join_player(gm.room_code, "Alice")
        state, err = gm.get_player_state(gm.room_code, joined["token"])
        self.assertIsNone(err)
        self.assertEqual(len(state["song_options"]), 4)
        self.assertEqual(len(state["artist_options"]), 4)
        self.assertIn(gm.get_current_song().title, state["song_options"])
        self.assertIn(gm.get_current_song().artist, state["artist_options"])

    def test_end_of_game_stats_and_fun_awards(self) -> None:
        clock = [0.0]
        gm = GameManager(rng=random.Random(1), clock=lambda: clock[0])
        songs = [
            Song(player="Alice", title="Song A1", artist="Artist A1", uri="spotify:track:s1"),
            Song(player="Alice", title="Song A2", artist="Artist A2", uri="spotify:track:s2"),
            Song(player="Bob", title="Song B1", artist="Artist B1", uri="spotify:track:s3"),
        ]
        gm.start_new_game(
            {"Alice": "u1", "Bob": "u2"},
            songs,
            guess_owner=True,
            guess_song=True,
            song_mode="both_separate",
        )
        alice_tok = gm.join_player(gm.room_code, "Alice")[0]["token"]
        bob_tok = gm.join_player(gm.room_code, "Bob")[0]["token"]

        # Play through all 3 rounds:
        # - Whenever it's Alice's own song, Alice wrongly guesses Bob (amnesiac_owner)
        # - Whenever it's Bob's song, Alice claims it's Alice (narcissist)
        # - Bob always spots the real owner fast (speed_demon, best_fan, hot_streak, sniper)
        for _ in range(3):
            song = gm.get_current_song()
            clock[0] += 1.2
            gm.submit_vote(gm.room_code, bob_tok, song.owners[0], guess_type="owner")
            gm.submit_vote(gm.room_code, bob_tok, song.title, guess_type="song")
            gm.submit_vote(gm.room_code, bob_tok, song.artist, guess_type="artist")

            clock[0] += 3.0
            if "Alice" in song.owners:
                gm.submit_vote(gm.room_code, alice_tok, "Bob", guess_type="owner")
            else:
                gm.submit_vote(gm.room_code, alice_tok, "Alice", guess_type="owner")

            gm.reveal_round()
            gm.advance()

        final_state, err = gm.get_player_state(gm.room_code, alice_tok)
        self.assertIsNone(err)
        self.assertTrue(final_state["finished"])
        stats = final_state["stats"]
        self.assertEqual(stats["rounds_played"], 3)
        self.assertGreater(stats["total_votes"], 0)

        by_id = {a["id"]: a for a in stats["awards"]}
        self.assertEqual(by_id["amnesiac_owner"]["player"], "Alice")
        self.assertEqual(by_id["amnesiac_owner"]["vars"]["n"], 2)
        self.assertEqual(by_id["narcissist"]["player"], "Alice")
        self.assertEqual(by_id["narcissist"]["vars"]["n"], 1)
        self.assertEqual(by_id["speed_demon"]["player"], "Bob")
        self.assertEqual(by_id["sniper"]["player"], "Bob")
        self.assertEqual(by_id["blind_test_king"]["player"], "Bob")
        self.assertEqual(by_id["hot_streak"]["player"], "Bob")
        self.assertEqual(by_id["hot_streak"]["vars"]["n"], 3)
        self.assertEqual(by_id["best_fan"]["player"], "Bob")
        self.assertEqual(by_id["best_fan"]["vars"]["target"], "Alice")
        self.assertEqual(by_id["best_fan"]["vars"]["n"], 2)
        self.assertEqual(by_id["open_book"]["player"], "Alice")

    def test_replay_prefers_unplayed_songs_and_exposes_tracklist(self) -> None:
        gm = GameManager(rng=random.Random(7))
        songs = [
            Song(player="Alice", title=f"A{i}", artist=f"ArtA{i}", uri=f"spotify:track:a{i}")
            for i in range(6)
        ] + [
            Song(player="Bob", title=f"B{i}", artist=f"ArtB{i}", uri=f"spotify:track:b{i}")
            for i in range(6)
        ]
        gm.start_new_game(
            {"Alice": "u1", "Bob": "u2"},
            songs,
            guess_owner=True,
            guess_song=True,
            songs_per_player=2,
        )
        room = gm.room_code
        first_game_id = gm.get_current_payload()["game_id"]
        alice_join, _ = gm.join_player(room, "Alice")
        alice_tok = alice_join["token"]

        # URI is hidden before reveal, exposed after reveal
        pre_state, _ = gm.get_player_state(room, alice_tok)
        self.assertNotIn("uri", pre_state)
        gm.reveal_round()
        post_state, _ = gm.get_player_state(room, alice_tok)
        self.assertIn("uri", post_state)

        first_game_uris: list[str] = []
        while True:
            cur = gm.get_current_song()
            if cur is None:
                break
            first_game_uris.append(cur.uri)
            gm.reveal_round()
            gm.advance()

        self.assertEqual(len(first_game_uris), 4)
        finished_state, _ = gm.get_player_state(room, alice_tok)
        self.assertTrue(finished_state["finished"])
        self.assertTrue(finished_state["can_replay"])
        self.assertEqual([t["uri"] for t in finished_state["tracklist"]], first_game_uris)
        self.assertTrue(all(t["owner"] in {"Alice", "Bob"} for t in finished_state["tracklist"]))

        # Replay keeps room & joined players, resets scores, and picks completely different songs
        replay_info, err = gm.replay_with_new_songs()
        self.assertIsNone(err)
        self.assertEqual(replay_info["room_code"], room)
        self.assertGreater(replay_info["game_id"], first_game_id)
        self.assertEqual(replay_info["total"], 4)
        self.assertEqual(replay_info["new_tracks_count"], 4)

        replayed_state, err = gm.get_player_state(room, alice_tok)
        self.assertIsNone(err)
        self.assertFalse(replayed_state["finished"])
        self.assertEqual(replayed_state["my_score"], 0)
        self.assertEqual(replayed_state["index"], 1)

        second_game_uris: list[str] = []
        while True:
            cur = gm.get_current_song()
            if cur is None:
                break
            second_game_uris.append(cur.uri)
            gm.advance()
        self.assertEqual(set(first_game_uris) & set(second_game_uris), set())

    def test_last_three_rounds_hide_scores_and_ranking_but_keep_outcomes(self) -> None:
        gm = GameManager(rng=random.Random(11))
        songs = [
            Song(player="Alice" if i % 2 == 0 else "Bob", title=f"T{i}", artist=f"A{i}", uri=f"spotify:track:t{i}")
            for i in range(5)
        ]
        gm.start_new_game({"Alice": "u1", "Bob": "u2"}, songs, guess_owner=True, guess_song=True)
        alice_tok = gm.join_player(gm.room_code, "Alice")[0]["token"]
        bob_tok = gm.join_player(gm.room_code, "Bob")[0]["token"]

        # Rounds 1 & 2 (index 0, 1 of 5): scores visible
        for _ in range(2):
            cur = gm.get_current_song()
            gm.submit_vote(gm.room_code, alice_tok, cur.owners[0], guess_type="owner")
            gm.reveal_round()
            st, _ = gm.get_player_state(gm.room_code, alice_tok)
            self.assertFalse(st["hide_scores"])
            self.assertIsNotNone(st["my_score"])
            self.assertIsNotNone(st["leaderboard"][0]["score"])
            gm.advance()

        # Rounds 3, 4, 5 (last 3 rounds): scores & ranking hidden, per-criterion outcomes kept
        for _ in range(3):
            cur = gm.get_current_song()
            gm.submit_vote(gm.room_code, alice_tok, cur.owners[0], guess_type="owner")
            gm.submit_vote(gm.room_code, bob_tok, "Alice" if cur.owners[0] == "Bob" else "Bob", guess_type="owner")
            gm.reveal_round()
            st, _ = gm.get_player_state(gm.room_code, alice_tok)
            self.assertTrue(st["hide_scores"])
            self.assertIsNone(st["my_score"])
            self.assertIsNone(st["my_points_earned"])
            self.assertTrue(st["my_correct"])
            # Leaderboard sorted alphabetically, scores None, outcomes exposed
            self.assertEqual([e["player"] for e in st["leaderboard"]], ["Alice", "Bob"])
            self.assertIsNone(st["leaderboard"][0]["score"])
            self.assertTrue(st["leaderboard"][0]["owner_correct"])
            self.assertFalse(st["leaderboard"][1]["owner_correct"])
            gm.advance()

        # Game over: full scores & sorted leaderboard revealed again
        final_st, _ = gm.get_player_state(gm.room_code, alice_tok)
        self.assertTrue(final_st["finished"])
        self.assertGreater(final_st["my_score"], 0)
        self.assertGreater(final_st["leaderboard"][0]["score"], 0)

    def test_all_voted_shortens_reveal_countdown_to_10s_only_if_above_10s(self) -> None:
        now = [100.0]
        gm = GameManager(rng=random.Random(3), clock=lambda: now[0], scoring_window_seconds=30.0)
        songs = [
            Song(player="Alice", title="T1", artist="A1", uri="spotify:track:1"),
            Song(player="Bob", title="T2", artist="A2", uri="spotify:track:2"),
        ]
        gm.start_new_game({"Alice": "u1", "Bob": "u2"}, songs, guess_owner=True, guess_song=False)
        alice_tok = gm.join_player(gm.room_code, "Alice")[0]["token"]
        bob_tok = gm.join_player(gm.room_code, "Bob")[0]["token"]

        # After 5s (25s left): only Alice votes -> stays at 25s
        now[0] = 105.0
        gm.submit_vote(gm.room_code, alice_tok, "Alice", guess_type="owner")
        self.assertEqual(gm.get_host_round_state()["reveal_remaining_s"], 25)

        # Bob votes at 105s (all voted, 25s > 10s) -> shortened to 10s
        gm.submit_vote(gm.room_code, bob_tok, "Alice", guess_type="owner")
        self.assertEqual(gm.get_host_round_state()["reveal_remaining_s"], 10)

        # Round 2: if <= 10s remain (e.g. 6s left), all voting must NOT extend it back to 10s
        gm.advance()
        now[0] = 129.0  # 24s elapsed -> 6s remaining
        gm.submit_vote(gm.room_code, alice_tok, "Bob", guess_type="owner")
        gm.submit_vote(gm.room_code, bob_tok, "Bob", guess_type="owner")
        self.assertEqual(gm.get_host_round_state()["reveal_remaining_s"], 6)

    def test_player_tokens_reject_client_chosen_fixation_and_cap_lobby(self) -> None:
        from spotishuffle.game import MAX_LOBBY_PLAYERS

        gm = GameManager()
        code = gm.ensure_lobby()

        # Client-chosen token is ignored when not previously issued by this room
        reg, err = gm.register_lobby_player(
            code,
            "Alice",
            "playlist_url",
            "https://open.spotify.com/playlist/1",
            "Alice PL",
            existing_token="attacker-fixed-token",
        )
        self.assertIsNone(err)
        self.assertNotEqual(reg["token"], "attacker-fixed-token")
        self.assertFalse(gm.is_valid_player_token("attacker-fixed-token"))
        self.assertTrue(gm.is_valid_player_token(reg["token"]))

        # Existing issued token CAN be reused to update registration
        reg_upd, err_upd = gm.register_lobby_player(
            code,
            "Alice",
            "playlist_url",
            "https://open.spotify.com/playlist/2",
            "Alice PL 2",
            existing_token=reg["token"],
        )
        self.assertIsNone(err_upd)
        self.assertEqual(reg_upd["token"], reg["token"])

        # Enforce MAX_LOBBY_PLAYERS cap
        for i in range(1, MAX_LOBBY_PLAYERS):
            _, e = gm.register_lobby_player(
                code, f"P{i}", "playlist_url", f"https://open.spotify.com/playlist/{i}", f"PL {i}"
            )
            self.assertIsNone(e)
        overflow, overflow_err = gm.register_lobby_player(
            code, "Extra", "playlist_url", "https://open.spotify.com/playlist/x", "PL X"
        )
        self.assertIsNone(overflow)
        self.assertIn("full", overflow_err.lower())

        # join_player also rejects arbitrary client-chosen tokens
        songs = [Song(player="Alice", title="T1", artist="A1", uri="spotify:track:1")]
        gm.start_new_game({"Alice": "u1"}, songs)
        joined, join_err = gm.join_player(gm.room_code, "Alice", existing_token="fixed-join-tok")
        self.assertIsNone(join_err)
        self.assertNotEqual(joined["token"], "fixed-join-tok")
        self.assertFalse(gm.is_valid_player_token("fixed-join-tok"))
        self.assertTrue(gm.is_valid_player_token(joined["token"]))


class TestPlayerStore(unittest.TestCase):
    def test_save_load_and_corrupt_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "players.json"
            store = PlayerStore(path)

            self.assertEqual(store.load(), {})

            expected = {"Alice": "https://open.spotify.com/playlist/1", "O'Neil": "https://open.spotify.com/playlist/2"}
            store.save(expected)
            self.assertEqual(store.load(), expected)

            path.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(store.load(), {})


if __name__ == "__main__":
    unittest.main()
