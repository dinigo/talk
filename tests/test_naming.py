from src.core import naming


def test_safe_filename_replaces_illegal_chars():
    assert naming.safe_filename('a/b:c*d?e') == 'a_b_c_d_e'


def test_safe_filename_strips_and_falls_back():
    assert naming.safe_filename('   ') == 'Podcast'
    assert naming.safe_filename('', fallback='X') == 'X'
    # A name made only of illegal chars becomes underscores (truthy), no fallback.
    assert naming.safe_filename('///') == '___'


def test_safe_filename_keeps_valid_names():
    assert naming.safe_filename('Un Tema al Día') == 'Un Tema al Día'


def test_strip_title_prefix_removes_real_prefix():
    assert naming.strip_title_prefix('Hello world. Body.', 'Hello world.') == 'Body.'


def test_strip_title_prefix_ignores_surrounding_whitespace():
    assert naming.strip_title_prefix('  Title  Rest of body', 'Title') == 'Rest of body'


def test_strip_title_prefix_does_not_char_strip():
    # str.lstrip('Title') would eat the leading 'T','i','t','l','e' of "Titans";
    # strip_title_prefix must not, because 'Title' is not an actual prefix.
    assert naming.strip_title_prefix('Titans clash today', 'Title') == 'Titans clash today'


def test_strip_title_prefix_empty_title_noop():
    assert naming.strip_title_prefix('anything', '') == 'anything'
