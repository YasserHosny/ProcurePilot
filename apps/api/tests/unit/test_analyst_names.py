"""PPS-273: the analyst finds the supplier or product a question names in its catalogue."""

from uuid import uuid4

from procurepilot_api.modules.analyst.names import CatalogueEntry, find_mention

DAHABI = CatalogueEntry(uuid4(), "الذهبي للتموين")
WAFRA = CatalogueEntry(uuid4(), "الوفرة للمواد الغذائية")
QASSIM = CatalogueEntry(uuid4(), "خضار القصيم الطازجة")
SUPPLIERS = (DAHABI, WAFRA, QASSIM)

RICE_10 = CatalogueEntry(uuid4(), "أرز بسمتي (كيس 10 كجم)", ("basmati rice 10kg",))
RICE_5 = CatalogueEntry(uuid4(), "أرز بسمتي (كيس 5 كجم)")
OIL = CatalogueEntry(uuid4(), "زيت دوار الشمس (تنكة 18 لتر)", ("sunflower oil",))
PRODUCTS = (RICE_10, RICE_5, OIL)


def _entries(question: str, catalogue: tuple[CatalogueEntry, ...]) -> tuple[CatalogueEntry, ...]:
    mention = find_mention(question, catalogue)
    return () if mention is None else mention.entries


def test_the_full_name_matches_its_supplier() -> None:
    assert _entries("كم أنفقنا مع الذهبي للتموين هذا الشهر؟", SUPPLIERS) == (DAHABI,)


def test_a_part_of_a_name_that_only_one_supplier_has_matches_it() -> None:
    assert _entries("How much did we spend with الذهبي this month?", SUPPLIERS) == (DAHABI,)


def test_letter_forms_and_diacritics_do_not_matter() -> None:
    """أ/إ/ا, ة/ه and ى/ي fold together; tashkeel is ignored."""
    assert _entries("الإنفاق مع الوفره للمواد", SUPPLIERS) == (WAFRA,)
    assert _entries("الإنفاق مع الذَّهبي", SUPPLIERS) == (DAHABI,)


def test_an_alias_matches_its_product() -> None:
    assert _entries("spend on sunflower oil last month", PRODUCTS) == (OIL,)


def test_the_full_product_name_wins_over_a_shared_shorter_name() -> None:
    assert _entries("ما الإنفاق على أرز بسمتي (كيس 10 كجم)؟", PRODUCTS) == (RICE_10,)


def test_a_name_two_products_share_is_ambiguous() -> None:
    mention = find_mention("ما الإنفاق على أرز بسمتي؟", PRODUCTS)

    assert mention is not None
    assert set(mention.entries) == {RICE_10, RICE_5}
    assert mention.phrase == "ارز بسمتي"


def test_a_close_misspelling_of_a_whole_name_matches() -> None:
    assert _entries("spend with الذهبى للتمويين", SUPPLIERS) == (DAHABI,)


def test_short_or_common_words_do_not_match() -> None:
    """Parts under four letters («كيس», «كجم», «10») never name a product on their own."""
    assert _entries("how much did we spend on كيس 10 كجم", PRODUCTS) == ()
    assert _entries("How much have we spent this month?", SUPPLIERS) == ()
    assert find_mention("", SUPPLIERS) is None


def test_a_word_several_names_share_names_none_of_them() -> None:
    """«supplier» in every supplier's name is not a mention of any one of them."""
    first = CatalogueEntry(uuid4(), "Acme Supplier 1")
    second = CatalogueEntry(uuid4(), "Acme Supplier 2")

    assert find_mention("What is our supplier risk score?", (first, second)) is None
    assert _entries("How reliable is Acme Supplier 2?", (first, second)) == (second,)


def test_a_question_word_does_not_name_a_supplier_that_happens_to_contain_it() -> None:
    spend = CatalogueEntry(uuid4(), "Spend Solutions")
    acme = CatalogueEntry(uuid4(), "Acme Foods")

    assert find_mention("How much did we spend last month?", (spend, acme)) is None
    assert _entries("How much did we spend with Spend Solutions?", (spend, acme)) == (spend,)


def test_two_suppliers_named_separately_are_both_returned_to_ask_about() -> None:
    acme = CatalogueEntry(uuid4(), "Acme")
    continental = CatalogueEntry(uuid4(), "Continental Foods")

    mention = find_mention(
        "How much did we spend with Acme and Continental Foods?", (acme, continental)
    )

    assert mention is not None and mention.separate
    assert set(mention.entries) == {acme, continental}


def test_a_pack_size_the_question_gives_must_be_the_products_own() -> None:
    rice = CatalogueEntry(uuid4(), "Basmati Rice (10 kg)")

    assert find_mention("How much did we spend on Basmati Rice (20 kg)?", (rice,)) is None
    assert _entries("How much did we spend on Basmati Rice (10 kg)?", (rice,)) == (rice,)
    assert _entries("How much did we spend on basmati rice?", (rice,)) == (rice,)
