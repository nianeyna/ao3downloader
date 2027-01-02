"""Tests for ao3downloader.console — messages for the person running the script."""

from typing import Iterator

import pytest

from ao3downloader import console


@pytest.fixture(autouse=True)
def restore_handlers() -> Iterator[None]:
    """Leave the console logger as it was found, so that showing messages here doesn't leak into other tests."""

    handlers = list(console.logger.handlers)
    yield
    console.logger.handlers[:] = handlers


def test_messages_are_not_shown_until_asked_for(capsys: pytest.CaptureFixture[str]) -> None:
    console.logger.info('hello')

    assert capsys.readouterr().out == ''


@pytest.mark.parametrize('message', [
    'finished page 1, starting page 2',
    'two\nlines',
    'https://archiveofourown.org/tags/a%20b/works', # must not be treated as a format string
    'limit is {} seconds',
], ids=['plain', 'multiline', 'percent', 'braces'])
def test_messages_are_printed_exactly_as_written(message: str, capsys: pytest.CaptureFixture[str]) -> None:
    console.show_in_terminal()

    console.logger.info(message)

    assert capsys.readouterr().out == message + '\n'


def test_messages_of_every_level_are_printed(capsys: pytest.CaptureFixture[str]) -> None:
    console.show_in_terminal()

    console.logger.info('one')
    console.logger.warning('two')
    console.logger.error('three')

    assert capsys.readouterr().out == 'one\ntwo\nthree\n'


def test_showing_messages_twice_does_not_print_them_twice(capsys: pytest.CaptureFixture[str]) -> None:
    console.show_in_terminal()
    console.show_in_terminal()

    console.logger.info('hello')

    assert capsys.readouterr().out == 'hello\n'
