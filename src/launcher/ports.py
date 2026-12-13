"""
Check of the host ports before the services are started
Проверка портов хоста перед запуском сервисов
"""

import socket


def is_port_in_use(port: int, host: str = '127.0.0.1', timeout: float = 1.0) -> bool:
    """
    Check whether something already listens on the port (a leftover of a previous run, another mode, another program)
    Проверяет, слушает ли уже кто-то порт (остаток прошлого запуска, другой режим, другая программа)

    Args:
        port: TCP port to check
        host: Host to connect to
        timeout: Connection timeout, sec.
    Returns:
        bool: True if a connection to the port succeeded, i.e. the port is taken
    """
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
