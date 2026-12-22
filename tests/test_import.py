def test_is_importable() -> None:
    from molu import (  # noqa: PLC0415, F401
        app,
        cli,
        tools,
        loader,
        runner,
        schema,
        server,
        content,
        logging,
        registry,
        transport,
    )
