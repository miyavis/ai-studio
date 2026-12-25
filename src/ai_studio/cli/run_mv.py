"""Read-only MV launcher for the director workflow."""


def main():
    from ai_studio.core.production.director_job import launcher

    return launcher("mv")


if __name__ == "__main__":
    raise SystemExit(main())
