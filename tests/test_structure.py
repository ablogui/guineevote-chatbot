"""Données structurées contre la base locale de GuinéeVote (sautés si elle est injoignable)."""
import os

import psycopg
import pytest

from app.structure import Structure

DSN = os.environ.get("SOURCE_DATABASE_URL") or "postgresql://postgres@127.0.0.1:5432/guineevote"


@pytest.fixture(scope="module")
def structure():
    try:
        with psycopg.connect(DSN, connect_timeout=2) as c:
            if not c.execute("SELECT count(*) FROM electoral_cartography").fetchone()[0]:
                pytest.skip("cartographie vide")
    except psycopg.Error:
        pytest.skip("base locale injoignable")
    return Structure(DSN)


def test_national_par_region(structure):
    [e] = structure.statistiques()
    assert e["source_id"] == "structure:cartographie:national" and "Par région" in e["content"]


def test_prefecture_sans_accents_ni_casse(structure):
    [e] = structure.statistiques("boffa")
    assert e["title"] == "Cartographie électorale : préfecture de Boffa" and "Par commune" in e["content"]


def test_lieu_inconnu(structure):
    assert structure.statistiques("Atlantide") == []


def test_rapports_ne_montrent_que_le_publie(structure):
    with psycopg.connect(DSN) as c:
        publies = c.execute("SELECT count(*) FROM bureau_vote_reports WHERE status = 'published'"
                            " AND deleted_at IS NULL").fetchone()[0]
    extraits = structure.rapports()
    assert len([e for e in extraits if e["source_id"].startswith("structure:rapport:")]) == min(publies, 5)
    assert all("observer" not in e["content"].lower() for e in extraits)
