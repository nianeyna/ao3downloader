"""Custom exceptions go here."""


class Ao3DownloaderException(Exception):
    pass


class TimeoutException(Ao3DownloaderException):
    pass


class LockedException(Ao3DownloaderException):
    pass


class DeletedException(Ao3DownloaderException):
    pass


class HiddenException(Ao3DownloaderException):
    pass


class ProceedException(Ao3DownloaderException):
    pass


class DownloadException(Ao3DownloaderException):
    pass


class LoginException(Ao3DownloaderException):
    pass


class InvalidLinkException(Ao3DownloaderException):
    pass


class InvalidStatusCodeException(Ao3DownloaderException):
    pass


class CloudflareException(Ao3DownloaderException):
    pass


class PdfParsingException(Ao3DownloaderException):
    pass


class SeriesLinkException(Ao3DownloaderException):
    pass


class IdSearchException(Ao3DownloaderException):
    pass


class OutOfTimeException(Ao3DownloaderException):
    pass
