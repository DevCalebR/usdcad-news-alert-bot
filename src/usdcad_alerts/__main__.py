from .env_loader import load_dotenv


def _main() -> None:
    load_dotenv()
    from .cli import main

    main()


if __name__ == "__main__":
    _main()
