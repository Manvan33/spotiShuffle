(() => {
    const STORAGE_KEY = "spotishuffle_lang";

    const ICONS = {
        music: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>',
        mic: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" x2="12" y1="19" y2="22"/></svg>',
        user: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>',
        play: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>',
        pause: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/></svg>',
        prev: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><polygon points="19 20 9 12 19 4 19 20"/><rect x="5" y="5" width="2.5" height="14" rx="1"/></svg>',
        next: '<svg class="ico" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 4 15 12 5 20 5 4"/><rect x="16.5" y="5" width="2.5" height="14" rx="1"/></svg>',
        check: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>',
        x: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
        clock: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>',
        eye: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>',
        lyrics: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6h16"/><path d="M4 12h10"/><path d="M4 18h7"/><circle cx="17.5" cy="17.5" r="2.5"/><path d="M20 17.5V10"/></svg>',
        help: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
        logout: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>',
        copy: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
        chevronDown: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>',
    };

    const DICT = {
        en: {
            // Setup page
            "setup.title": "SpotiShuffle Setup",
            "setup.help": "Help",
            "setup.player_placeholder": "Player Name",
            "setup.playlist_placeholder": "Spotify Playlist Link",
            "setup.add_player": "+ Add Player",
            "setup.start_game": "Start Game",
            "setup.game_mode": "Game Mode",
            "setup.mode_hint": "Choose one or both challenges:",
            "setup.mode_owner": "Guess Playlist Owner",
            "setup.mode_owner_desc": "Guess which player added the song",
            "setup.mode_song": "Guess Song",
            "setup.mode_song_desc": "Blind test: hides cover, title & artist until reveal",
            "setup.song_sub_hint": "What should players guess for the song?",
            "setup.song_title_only": "Title only",
            "setup.song_artist_only": "Artist only",
            "setup.song_both_combined": "Title + Artist (same guess)",
            "setup.song_both_separate": "Title + Artist (separate)",
            "setup.loading": "Loading Playlists...",
            "setup.starting": "Starting...",
            "setup.spotify_login": "Open Spotify Login",
            "setup.err_no_player": "Please add at least one player with a valid Spotify playlist link.",
            "setup.err_no_mode": "Select at least one game mode (Guess Playlist Owner or Guess Song).",
            "setup.preparing": "Preparing {n} playlist(s)...",
            // Help modal
            "help.title": "How to Play SpotiShuffle",
            "help.s1_title": "1. Prepare Spotify",
            "help.s1_body": "Open Spotify on any device (desktop, phone, or web player) and make sure it is active. A Spotify Premium account is required for playback control.",
            "help.s2_title": "2. Add Players & Playlists",
            "help.s2_body": "Enter each player's name and paste a public Spotify playlist link. Use + Add Player or × to edit the list. Players are remembered automatically.",
            "help.s3_title": "3. Multiplayer Voting & Speed Scoring",
            "help.s3_li1": "Players scan the QR code (or open /join with the 4-letter room code) and pick their name on their phone.",
            "help.s3_li2": "Each round, everyone gets one locked-in vote per active challenge.",
            "help.s3_li3": "Faster correct answers earn more points (up to 1000 pts per challenge) when the host clicks Reveal.",
            "help.s3_li4": "After Reveal, players can view lyrics or vote to skip to the next track.",
            "help.s4_title": "4. Keyboard Shortcuts (Host)",
            "help.sc_space": "Reveal the answer",
            "help.sc_p": "Play / Pause",
            "help.sc_arrows": "Previous / Next song",
            "help.sc_esc": "Close this help window",
            "help.got_it": "Got it!",
            // Host game page
            "host.mode": "Mode",
            "host.room": "Room",
            "host.new_setup": "New Setup",
            "host.scoreboard": "Scoreboard",
            "host.join_phone": "Join on Phone",
            "host.joined_count": "{joined} / {total} joined",
            "host.copy_link": "Copy Join Link",
            "host.copied": "Copied!",
            "host.loading": "Loading...",
            "host.reveal_in": "Reveal in",
            "host.votes": "Votes",
            "host.ready": "Ready!",
            "host.skip": "Skip",
            "host.added_by": "Added by:",
            "host.show_lyrics": "Show Lyrics",
            "host.hide_lyrics": "Hide Lyrics",
            "host.loading_lyrics": "Loading lyrics...",
            "host.no_lyrics": "No lyrics found.",
            "host.prev": "Prev",
            "host.play": "Play",
            "host.pause": "Pause",
            "host.reveal": "Reveal",
            "host.auto_reveal_off": "Auto Reveal: OFF",
            "host.auto_reveal_on": "Auto Reveal: ON",
            "host.auto_reveal_sec": "Auto Reveal: {s}s",
            "host.next": "Next",
            "host.song_of": "Song {i} of {total}",
            "host.shortcuts": "Shortcuts: Space (Reveal) · P (Play/Pause) · ←/→ (Prev/Next)",
            "host.game_over": "Game Over!",
            "host.all_played": "All songs have been played.",
            "host.start_new": "Start New Game",
            "host.adjust_score": "Adjust Score",
            "host.guess_song_prompt": "Guess the song!",
            // Mobile player page
            "play.join_title": "Join a Game",
            "play.join_hint": "Enter the 4-letter room code shown on the host screen.",
            "play.find_room": "Find Room",
            "play.who_are_you": "Who are you?",
            "play.taken": "{name} (Taken)",
            "play.song_counter": "Song",
            "play.pts": "pts",
            "play.reveal_in": "Reveal in",
            "play.which_song": "Which song is playing?",
            "play.which_song_artist": "Which song & artist?",
            "play.which_artist": "Who is the artist?",
            "play.who_added": "Who added this song?",
            "play.added_by": "Added by {owner}",
            "play.all_locked": "All locked in ({v}/{j}) — Waiting for reveal...",
            "play.waiting_votes": "{v}/{j} ready — Faster answers earn more points",
            "play.vote_skip": "Vote Skip ({v}/{n})",
            "play.skip_voted": "Skip Voted ({v}/{n})",
            "play.lyrics": "Lyrics",
            "play.lyrics_title": "Lyrics",
            "play.show_choices": "Show choices",
            "play.hide_choices": "Hide choices",
            "play.leaderboard": "Leaderboard",
            "play.round_revealed": "Round Revealed (+0 pts)",
            "play.no_points": "No points this round",
            "play.chip_title": "Title",
            "play.chip_song_artist": "Song",
            "play.chip_artist": "Artist",
            "play.chip_owner": "Owner",
            "play.final_standings": "Final Standings",
            "play.join_another": "Join Another Game",
            "play.leave_confirm": "Leave this room to change player or join another game?",
            "play.err_code": "Enter a 4-letter room code.",
        },
        fr: {
            // Setup page
            "setup.title": "Configuration SpotiShuffle",
            "setup.help": "Aide",
            "setup.player_placeholder": "Nom du joueur",
            "setup.playlist_placeholder": "Lien de playlist Spotify",
            "setup.add_player": "+ Ajouter un joueur",
            "setup.start_game": "Lancer la partie",
            "setup.game_mode": "Mode de jeu",
            "setup.mode_hint": "Choisis un ou plusieurs défis :",
            "setup.mode_owner": "Deviner le joueur",
            "setup.mode_owner_desc": "Deviner qui a ajouté le morceau",
            "setup.mode_song": "Deviner la chanson",
            "setup.mode_song_desc": "Blind test : masque pochette, titre et artiste avant le reveal",
            "setup.song_sub_hint": "Que doivent deviner les joueurs pour le morceau ?",
            "setup.song_title_only": "Titre uniquement",
            "setup.song_artist_only": "Artiste uniquement",
            "setup.song_both_combined": "Titre + Artiste (même choix)",
            "setup.song_both_separate": "Titre + Artiste (séparés)",
            "setup.loading": "Chargement des playlists...",
            "setup.starting": "Démarrage...",
            "setup.spotify_login": "Ouvrir la connexion Spotify",
            "setup.err_no_player": "Ajoute au moins un joueur avec un lien de playlist Spotify valide.",
            "setup.err_no_mode": "Sélectionne au moins un mode de jeu.",
            "setup.preparing": "Préparation de {n} playlist(s)...",
            // Help modal
            "help.title": "Comment jouer à SpotiShuffle",
            "help.s1_title": "1. Préparer Spotify",
            "help.s1_body": "Ouvre Spotify sur un appareil (ordinateur, téléphone ou lecteur web) pour qu'il soit actif. Un compte Spotify Premium est requis pour contrôler la lecture.",
            "help.s2_title": "2. Ajouter les joueurs et playlists",
            "help.s2_body": "Indique le nom de chaque joueur et colle le lien d'une playlist Spotify publique. Utilise + Ajouter un joueur ou × pour modifier la liste.",
            "help.s3_title": "3. Votes multijoueur & score rapide",
            "help.s3_li1": "Les joueurs scannent le QR code (ou ouvrent /join avec le code à 4 lettres) et choisissent leur nom sur téléphone.",
            "help.s3_li2": "À chaque manche, chaque joueur dispose d'un vote unique et définitif par défi actif.",
            "help.s3_li3": "Plus la bonne réponse est rapide, plus elle rapporte (jusqu'à 1 000 pts par défi) au moment du Reveal.",
            "help.s3_li4": "Après le Reveal, les joueurs peuvent afficher les paroles ou voter pour passer au morceau suivant.",
            "help.s4_title": "4. Raccourcis clavier (Hôte)",
            "help.sc_space": "Révéler la réponse",
            "help.sc_p": "Lecture / Pause",
            "help.sc_arrows": "Morceau précédent / suivant",
            "help.sc_esc": "Fermer cette fenêtre d'aide",
            "help.got_it": "C'est compris !",
            // Host game page
            "host.mode": "Mode",
            "host.room": "Salle",
            "host.new_setup": "Nouveau setup",
            "host.scoreboard": "Classement",
            "host.join_phone": "Rejoindre sur mobile",
            "host.joined_count": "{joined} / {total} connecté(s)",
            "host.copy_link": "Copier le lien",
            "host.copied": "Copié !",
            "host.loading": "Chargement...",
            "host.reveal_in": "Reveal dans",
            "host.votes": "Votes",
            "host.ready": "Prêt !",
            "host.skip": "Skip",
            "host.added_by": "Ajouté par :",
            "host.show_lyrics": "Paroles",
            "host.hide_lyrics": "Masquer les paroles",
            "host.loading_lyrics": "Chargement des paroles...",
            "host.no_lyrics": "Paroles introuvables.",
            "host.prev": "Préc.",
            "host.play": "Lecture",
            "host.pause": "Pause",
            "host.reveal": "Reveal",
            "host.auto_reveal_off": "Auto Reveal : OFF",
            "host.auto_reveal_on": "Auto Reveal : ON",
            "host.auto_reveal_sec": "Auto Reveal : {s}s",
            "host.next": "Suivant",
            "host.song_of": "Morceau {i} sur {total}",
            "host.shortcuts": "Raccourcis : Espace (Reveal) · P (Lecture/Pause) · ←/→ (Préc./Suiv.)",
            "host.game_over": "Partie terminée !",
            "host.all_played": "Tous les morceaux ont été joués.",
            "host.start_new": "Nouvelle partie",
            "host.adjust_score": "Ajuster les scores",
            "host.guess_song_prompt": "Devine le morceau !",
            // Mobile player page
            "play.join_title": "Rejoindre une partie",
            "play.join_hint": "Entre le code de salle à 4 lettres affiché chez l'hôte.",
            "play.find_room": "Chercher",
            "play.who_are_you": "Qui es-tu ?",
            "play.taken": "{name} (Pris)",
            "play.song_counter": "Son",
            "play.pts": "pts",
            "play.reveal_in": "Reveal dans",
            "play.which_song": "Quel est le titre ?",
            "play.which_song_artist": "Quel titre et artiste ?",
            "play.which_artist": "Qui est l'artiste ?",
            "play.who_added": "Qui a ajouté ce son ?",
            "play.added_by": "Ajouté par {owner}",
            "play.all_locked": "Votes verrouillés ({v}/{j}) — En attente du reveal...",
            "play.waiting_votes": "{v}/{j} prêt(s) — Réponds vite pour plus de points",
            "play.vote_skip": "Passer ({v}/{n})",
            "play.skip_voted": "Skip voté ({v}/{n})",
            "play.lyrics": "Paroles",
            "play.lyrics_title": "Paroles",
            "play.show_choices": "Voir les choix",
            "play.hide_choices": "Masquer les choix",
            "play.leaderboard": "Classement",
            "play.round_revealed": "Manche révélée (+0 pt)",
            "play.no_points": "Aucun point cette manche",
            "play.chip_title": "Titre",
            "play.chip_song_artist": "Son",
            "play.chip_artist": "Artiste",
            "play.chip_owner": "Joueur",
            "play.final_standings": "Classement final",
            "play.join_another": "Rejoindre une autre partie",
            "play.leave_confirm": "Quitter cette salle pour changer de joueur ou rejoindre une autre partie ?",
            "play.err_code": "Entre un code de salle à 4 lettres.",
        },
    };

    const listeners = new Set();

    function detectLang() {
        try {
            const saved = localStorage.getItem(STORAGE_KEY);
            if (saved === "fr" || saved === "en") return saved;
        } catch {
            // Ignore storage errors
        }
        return (navigator.language || "en").toLowerCase().startsWith("fr") ? "fr" : "en";
    }

    let currentLang = detectLang();

    function t(key, vars = {}) {
        const table = DICT[currentLang] || DICT.en;
        let text = table[key] ?? DICT.en[key] ?? key;
        for (const [k, v] of Object.entries(vars)) {
            text = text.replaceAll(`{${k}}`, String(v));
        }
        return text;
    }

    function formatNumber(n) {
        const locale = currentLang === "fr" ? "fr-FR" : "en-US";
        return Number(n || 0).toLocaleString(locale);
    }

    function icon(name) {
        return ICONS[name] || "";
    }

    function applyToDOM() {
        document.documentElement.lang = currentLang;
        document.querySelectorAll("[data-i18n]").forEach((el) => {
            const key = el.getAttribute("data-i18n");
            if (key) el.textContent = t(key);
        });
        document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
            const key = el.getAttribute("data-i18n-placeholder");
            if (key) el.setAttribute("placeholder", t(key));
        });
        document.querySelectorAll(".lang-switch button[data-lang]").forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.lang === currentLang);
        });
    }

    function setLang(lang) {
        if (lang !== "fr" && lang !== "en") return;
        currentLang = lang;
        try {
            localStorage.setItem(STORAGE_KEY, lang);
        } catch {
            // Ignore
        }
        applyToDOM();
        listeners.forEach((fn) => fn(currentLang));
    }

    function onChange(fn) {
        listeners.add(fn);
    }

    document.addEventListener("click", (event) => {
        const btn = event.target.closest(".lang-switch button[data-lang]");
        if (btn) {
            setLang(btn.dataset.lang);
        }
    });

    window.SpotiI18n = {
        t,
        icon,
        formatNumber,
        setLang,
        getLang: () => currentLang,
        onChange,
        applyToDOM,
    };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", applyToDOM);
    } else {
        applyToDOM();
    }
})();
