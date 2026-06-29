from app import app


def test_homepage_renders():
    response = app.test_client().get('/')
    assert response.status_code == 200
    assert b'Smart Home Control' in response.data


def test_state_api_returns_device_state():
    response = app.test_client().get('/api/state')
    assert response.status_code == 200
    assert 'device_states' in response.get_json()