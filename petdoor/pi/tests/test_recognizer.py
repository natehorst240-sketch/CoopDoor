import numpy as np
import pytest

from petdoor.recognizer import Gallery

DIM = 16


def vec_for(seed, noise=0.05):
    rng = np.random.default_rng(seed)
    base = np.zeros(DIM, np.float32)
    base[seed % DIM] = 1.0
    return base + rng.normal(0, noise, DIM).astype(np.float32)


@pytest.fixture
def g(tmp_path):
    # Crop "files" carry the id of the dog they show: b"dog:<n>:<k>".
    def embed(path):
        dog, k = path.read_bytes().decode().split(":")[1:]
        return vec_for(int(dog)) + np.random.default_rng(int(k)).normal(0, 0.05, DIM)
    return Gallery(tmp_path, embed, threshold=0.8, margin=0.05, min_visits=3)


def visit(g, ev, dog, n=2):
    g.add_visit(ev, [f"dog:{dog}:{ev[-1]}{i}".encode() for i in range(n)])


def test_needs_enough_labelled_visits(g):
    for i in range(2):
        visit(g, f"him{i}", 1)
        g.label(f"him{i}", "him")
    m = g.score(vec_for(1))
    assert m.s_him > 0.8 and not m.ready and not m.match
    visit(g, "him2", 1)
    g.label("him2", "him")
    assert g.ready and g.score(vec_for(1)).match


def test_other_dog_rejected_and_negatives_count(g):
    for i in range(3):
        visit(g, f"him{i}", 1); g.label(f"him{i}", "him")
    assert not g.score(vec_for(2)).match
    visit(g, "other0", 2); g.label("other0", "not_him")
    assert g.counts() == {"him": 3, "not_him": 1}
    chk = g.check()
    assert chk["him"] == {"visits": 3, "let_in": 3}
    assert chk["not_him"] == {"visits": 1, "let_in": 0}


def test_unlabel_forget_and_bad_ids(g):
    visit(g, "a1", 1)
    assert g.label("a1", "him") == "him"
    assert g.label("a1", None) == "unlabelled"
    assert g.counts()["him"] == 0
    with pytest.raises(KeyError):
        g.label("nothere", "him")
    with pytest.raises(ValueError):
        g.label("../etc", "him")
    with pytest.raises(ValueError):
        g.label("a1", "cat")
    g.label("a1", "not_him")
    g.forget()
    assert g.counts() == {"him": 0, "not_him": 0}


def test_embeddings_cached_across_restarts(tmp_path):
    calls = []

    def embed(path):
        calls.append(path)
        return vec_for(1)
    g1 = Gallery(tmp_path, embed, min_visits=1)
    g1.add_visit("e1", [b"x", b"y"])
    g1.label("e1", "him")
    assert len(calls) == 2
    Gallery(tmp_path, embed, min_visits=1)
    assert len(calls) == 2


def test_prunes_old_unlabelled(tmp_path):
    g = Gallery(tmp_path, lambda p: vec_for(1), keep_unlabelled=2)
    for i in range(4):
        g.add_visit(f"v{i}", [b"x"])
    assert len(list((tmp_path / "crops").iterdir())) == 2
