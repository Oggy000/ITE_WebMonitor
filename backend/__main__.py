import argparse
import errno
import logging
import signal

from waitress import create_server

from .app import create_app
from .config import Config, load_env
from .integrations import Runtime
from .store import Store


def main():
    parser = argparse.ArgumentParser(description="IoT Observatory · tým Blue")
    parser.add_argument("--demo", action="store_true", help="Izolovaná simulace bez MQTT a exportů")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_env()
    config = Config.from_env(demo=args.demo)
    store = Store(config)
    runtime = Runtime(store)
    app = create_app(store, runtime)
    try:
        server = create_server(app, host=config.host, port=config.port, threads=8,
                               max_request_body_size=16384, channel_timeout=30)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            parser.exit(1, f"Port {config.port} už používá jiný program. Zkuste PORT={config.port + 1} ./start.sh\n")
        raise

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        runtime.start()
        logging.info("IoT Observatory at http://%s:%s · %s", config.host, config.port, "DEMO" if config.demo else "LIVE")
        server.run()
    except KeyboardInterrupt:
        logging.info("Stopping IoT Observatory")
    finally:
        runtime.stop()
        server.close()


if __name__ == "__main__":
    main()
