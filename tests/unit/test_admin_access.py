from services.gateway.app import _is_local_ip


def test_local_ip_detection():
    assert _is_local_ip("127.0.0.1")
    assert _is_local_ip("172.17.0.2")
    assert _is_local_ip("192.168.1.10")
    assert not _is_local_ip("8.8.8.8")
    assert not _is_local_ip("not-an-ip")
