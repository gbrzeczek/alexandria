from app.core.text import fold, polish_sort_key, slugify, title_from_filename


def test_fold_polish_diacritics() -> None:
    assert fold("Zażółć gęślą jaźń ŁÓDŹ") == "zazolc gesla jazn lodz"


def test_slugify() -> None:
    assert slugify("Biblioteka Łódzka") == "biblioteka-lodzka"
    assert slugify("!!!") == "library"


def test_polish_collation_orders_diacritics_after_base_letter() -> None:
    words = ["Żeromski", "Zola", "Łęcka", "Lem", "Ćwierć", "Czapski", "Mann", "ósemka", "Orwell"]
    ordered = sorted(words, key=polish_sort_key)
    assert ordered == [
        "Czapski",
        "Ćwierć",
        "Lem",
        "Łęcka",
        "Mann",
        "Orwell",
        "ósemka",
        "Zola",
        "Żeromski",
    ]


def test_title_from_filename() -> None:
    assert title_from_filename("Lalka_[retail]_(2019).epub") == "Lalka"
    assert title_from_filename("ziemia.obiecana.mobi") == "ziemia obiecana"
