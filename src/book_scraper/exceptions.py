"""
Exceptions that tell whether a failed page load is worth repeating
Исключения, по которым видно, имеет ли смысл повторять неудачную загрузку страницы
"""


class PermanentScrapeError(Exception):
    """
    The error will repeat on every attempt (page not found, unexpected page data): do not retry
    Ошибка повторится при любой попытке (страницы нет, неожиданные данные на странице): повтор не нужен
    """


class TemporaryScrapeError(Exception):
    """
    The error may go away on its own (server error, no response, rate limit): retry is worth it
    Ошибка может пройти сама (ошибка сервера, нет ответа, ограничение частоты): повтор имеет смысл
    """
