"""Which new passwords are refused because everybody tries them first."""
import pytest

from backend.app.auth.common import is_common


@pytest.mark.parametrize('password', ['1234567890', '0987654321', 'qwertyuiop', 'Qwerty12345', 'abcd1234567', '1q2w3e4r5t', '1qaz2wsx3edc', 'aaaaaaaaaa',
    '1212121212', 'abcabcabcabc', 'password123', 'Password@123', 'P@ssw0rd2026', 'passwordpassword', 'iloveyou123', 'ILoveYou!!!!', 'Welcome@123',
    'admin123456', 'Admin@12345', 'football2026', 'Krishna@123', 'India@12345', 'my password 1', 'buyyet2026!', '111111111122'])
def test_common(password):
    assert is_common(password)


@pytest.mark.parametrize('password', ['kettle-river-42', 'BlueMug7Tram', 'xK9#mQ2$vL', 'Fictional account password 42!', 'rain on tin roofs', 'Tr0mbone&Fig', 'पानी और चाय गरम'])
def test_fine(password):
    assert not is_common(password)
