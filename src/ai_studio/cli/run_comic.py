"""Read-only COMIC launcher for the director workflow."""


def main():
    from ai_studio.core.production.director_job import launcher

    return launcher("comic")


if __name__ == "__main__":
    raise SystemExit(main())
