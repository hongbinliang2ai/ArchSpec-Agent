import pytest

from archspec.official_discovery.plan import build_discovery_plan
from archspec.official_documents.lookup import prepare_lookup_plan


@pytest.mark.parametrize("display_year", ["2021版", "2021年版"])
def test_full_quoted_title_binds_city_and_year_without_changing_search_terms(display_year):
    query = f"《厦门市国土空间规划管理技术规定（{display_year}）》第6.3.7条"
    source = {"standard_code": "", "title": "厦门市国土空间规划管理技术规定（2021年版）"}
    discovery = build_discovery_plan(query)
    assert discovery.match_source(**source) == "TARGET"
    assert "厦门市国土空间规划管理技术规定" not in repr(discovery.public_dict())
    question = prepare_lookup_plan(query).question_plan
    assert question.matches_explicit_source(source)
    assert question.matches_source_target(question.explicit_source_targets()[0], source)
    assert not question.matches_explicit_source({**source, "title": source["title"].replace("厦门", "福州")})
    assert not question.matches_explicit_source({**source, "title": source["title"].replace("2021", "2022")})
