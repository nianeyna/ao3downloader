"""Offline regression tests for updating duplicate local copies of a work."""

from unittest.mock import Mock, call

import pytest

from ao3downloader.actions import updatefics


def _write_copy(folder, name, link, chapters):
    (folder / f'{name}.html').write_text(
        f'<div id="preface"><p class="message">'
        f'<a href="https://archiveofourown.org/">AO3</a><a href="{link}">Work</a>'
        f'</p><div class="meta"><dl class="tags"><dd>Chapters: {chapters}/?</dd>'
        f'</dl></div></div>',
        encoding='utf-8',
    )


@pytest.mark.parametrize('chapter_counts', [
    ('2', '10'),
    ('10', '2'),
    ('!', '2', '10'),
])
def test_update_uses_lowest_numeric_chapter_count(
        chapter_counts, fake_fileops, tmp_path, monkeypatch):
    first_work = 'https://archiveofourown.org/works/101'
    second_work = 'https://archiveofourown.org/works/102'
    for i, count in enumerate(chapter_counts):
        _write_copy(tmp_path, f'copy-{i}', first_work, count)
    _write_copy(tmp_path, 'other-work', second_work, '4')

    monkeypatch.setattr(updatefics, 'FileOps', lambda: fake_fileops)
    monkeypatch.setattr(updatefics.shared, 'update_folder', lambda _: str(tmp_path))
    monkeypatch.setattr(updatefics.shared, 'update_types', lambda _: ['HTML'])
    monkeypatch.setattr(updatefics.shared, 'links_only', lambda: False)
    monkeypatch.setattr(updatefics.shared, 'download_types', lambda _: ['HTML'])
    monkeypatch.setattr(updatefics.shared, 'images', lambda: False)
    monkeypatch.setattr(updatefics.shared, 'ao3_login', Mock())
    downloader = Mock()
    monkeypatch.setattr(updatefics, 'Ao3', Mock(return_value=downloader))

    updatefics.action()

    assert downloader.update.call_args_list == [call(first_work, '2'), call(second_work, '4')]
