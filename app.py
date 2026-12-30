"""Entrypoint for the SpotiShuffle Flask web application."""

from spotishuffle.web import create_app, main

app = create_app()

if __name__ == "__main__":
    main()
