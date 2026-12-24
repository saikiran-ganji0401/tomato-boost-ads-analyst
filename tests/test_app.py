from fastapi.testclient import TestClient
import pytest

from src import app as app_module
from src.app import app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def test_dashboard_routes_render(client: TestClient) -> None:
    ads = client.get("/")
    restaurant = client.get("/restaurant")
    assert ads.status_code == 200
    assert "Ads team dashboard" in ads.text
    assert "Weekly delivered-order GMV" in ads.text
    assert restaurant.status_code == 200
    assert "Restaurant performance" in restaurant.text


def test_health_reports_built_database(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database_ready": True}


def test_ask_returns_required_shape_and_executed_sql(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        app_module,
        "_generate_sql",
        lambda question: {"sql": "SELECT COUNT(*) AS order_count FROM fct_orders"},
    )
    response = client.post("/api/ask", json={"question": "How many orders are there?"})
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"answer", "value", "sql"}
    assert payload["value"] == 811935
    assert payload["sql"].startswith("SELECT COUNT(*)")
    assert payload["sql"].endswith("LIMIT 200")


def test_ask_clarifies_without_running_sql(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        app_module,
        "_generate_sql",
        lambda question: {"clarification": "Which city and date range do you mean?"},
    )
    response = client.post("/api/ask", json={"question": "How did ads do?"})
    assert response.status_code == 200
    assert response.json() == {
        "answer": "Which city and date range do you mean?",
        "value": None,
        "sql": "",
    }


def test_ask_refuses_data_changes_without_calling_llm(client: TestClient) -> None:
    response = client.post(
        "/api/ask",
        json={"question": "Delete all the orders from the database"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "answer": "I can answer questions about the data, but I cannot change it.",
        "value": None,
        "sql": "",
    }


def test_ask_reports_missing_provider_key(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    response = client.post("/api/ask", json={"question": "What was total GMV?"})
    assert response.status_code == 503
    assert "Set OPENAI_API_KEY" in response.json()["detail"]


def test_chart_endpoint_only_accepts_approved_read_queries(client: TestClient) -> None:
    response = client.post(
        "/api/chart",
        json={"sql": "SELECT city, COUNT(*) AS restaurants FROM dim_restaurants GROUP BY city"},
    )
    assert response.status_code == 200
    assert response.json()["data"]
    denied = client.post("/api/chart", json={"sql": "SELECT * FROM raw_orders"})
    assert denied.status_code == 400


def test_answer_query_can_be_rendered_as_chart(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        app_module,
        "_generate_sql",
        lambda question: {
            "sql": "SELECT city, COUNT(*) AS restaurants "
            "FROM dim_restaurants GROUP BY city"
        },
    )
    response = client.post("/api/ask", json={"question": "Show restaurants by city"})
    assert response.status_code == 200
    chart = client.post("/api/chart", json={"sql": response.json()["sql"]})
    assert chart.status_code == 200
    assert chart.json()["data"]


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM fct_orders",
        "SELECT * FROM raw_orders",
        "SELECT customer_id FROM fct_orders",
        "SELECT * FROM fct_orders",
        "SELECT * FROM read_csv_auto('other.csv')",
        "SELECT 1; DROP TABLE fct_orders",
    ],
)
def test_sql_validator_rejects_writes_and_unapproved_sources(query: str) -> None:
    with pytest.raises(ValueError):
        app_module._validated_query(query)


def test_sql_validator_allows_aggregated_customer_counts() -> None:
    query = app_module._validated_query(
        "SELECT COUNT(DISTINCT customer_id) AS customers FROM fct_orders"
    )
    assert "COUNT(DISTINCT customer_id)" in query
