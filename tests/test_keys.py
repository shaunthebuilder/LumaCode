import shlex

import pytest

from lumacode import keys


@pytest.fixture
def chain(monkeypatch):
    """A pretend Keychain; calls holds every argv, so a test can look for leaks."""
    store, calls = {}, []

    def fake(args, stdin=None):
        calls.append(args)
        if args[0] == "-i":
            a = shlex.split(stdin)
            store[a[a.index("-a") + 1]] = a[a.index("-w") + 1]
            return 0, ""
        name = args[args.index("-a") + 1]
        if args[0] == "delete-generic-password":
            return (0, "") if store.pop(name, None) else (44, "")
        return (0, store[name] + "\n") if name in store else (44, "")
    monkeypatch.setattr(keys, "_security", fake)
    monkeypatch.setattr(keys, "_CACHE", {})
    return store, calls


def test_a_key_is_saved_read_and_removed_without_showing_in_argv(chain):
    store, calls = chain
    assert keys.get("openai") is None and keys.hint("openai") is None
    keys.put("openai", "  sk-abcdef123456$!  ")
    assert keys.get("openai") == "sk-abcdef123456$!" and keys.hint("openai") == "…56$!"
    assert not any("sk-abcdef" in x for a in calls for x in a)
    keys.drop("openai")
    assert keys.get("openai") is None and not store


@pytest.mark.parametrize("bad", ["", "short", "has a space in it", 'quote"inside1', "back\\slash12", "line\nbreak123", "é" * 12, None, "x" * 513])
def test_a_value_that_is_no_key_is_refused_without_repeating_it(chain, bad):
    with pytest.raises(ValueError) as e:
        keys.put("openai", bad)
    assert not chain[0] and (not bad or len(bad) < 6 or bad not in str(e.value))


def test_a_keychain_that_does_not_save_is_reported(chain, monkeypatch):
    monkeypatch.setattr(keys, "_security", lambda args, stdin=None: (0, ""))
    with pytest.raises(ValueError, match="didn't save"):
        keys.put("openai", "sk-abcdef123456")
    with pytest.raises(ValueError):
        keys.get("../x")
