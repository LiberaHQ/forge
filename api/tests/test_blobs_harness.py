import hashlib


def test_blobs_and_harness_specs(client, make_user):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    data = b"a,b\n1,2\n"
    sha = hashlib.sha256(data).hexdigest()
    b = client.post(f"/v1/projects/{pid}/blobs", json={"sha256": sha}, headers=h).json()
    assert not b["exists"]
    client.put(b["upload_url"].replace("http://testserver", ""), content=data)
    assert client.post(f"/v1/projects/{pid}/blobs", json={"sha256": sha}, headers=h).json()["exists"]
    assert client.get(f"/v1/projects/{pid}/blobs", headers=h).json() == [{"ref": f"blob:{sha}", "size": len(data)}]
    got = client.get(f"/v1/projects/{pid}/blobs/{sha}", headers=h).json()
    assert client.get(got["url"].replace("http://testserver", "")).content == data
    assert client.get(f"/v1/projects/{pid}/blobs/{'0' * 64}", headers=h).status_code == 404

    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "t", "kind": "eval"}, headers=h).json()
    ok = {"harness": "analyst", "dataset": "t", "bundle": "k", "model": "m"}
    assert client.post(f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": ok}, headers=h).status_code == 201
    bad = {"dataset": "t", "bundle": "k", "model": "m"}
    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": bad}, headers=h)
    assert r.status_code == 422 and "agent" in r.json()["detail"]
    sets = {**ok, "sets": [{"name": "a"}, {"name": "a"}]}
    assert client.post(f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": sets}, headers=h).status_code == 422
    assert d["name"] == "t"
