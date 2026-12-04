import json

import boto3
from moto import mock_aws

from ancore_api.settings import Settings
from ancore_api.storage import S3Storage

CHAT = {"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]}


def _dataset(client, h, name="wp"):
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    return client.post(f"/v1/projects/{pid}/datasets", json={"name": name, "kind": "train"}, headers=h).json()


def _upload(client, h, did, body: bytes):
    link = client.post(f"/v1/datasets/{did}/upload", headers=h).json()
    assert link["method"] == "PUT"
    r = client.put(link["url"], content=body)  # no API key: the signed link is the permission
    assert r.status_code == 204, r.text
    return client.post(f"/v1/datasets/{did}/finalize", headers=h).json()


def test_upload_finalize_preview_download(client, make_user):
    h = make_user()
    d = _dataset(client, h)
    body = "\n".join(json.dumps(CHAT) for _ in range(5)).encode() + b"\n"
    d = _upload(client, h, d["id"], body)
    assert d["status"] == "ready" and d["row_count"] == 5, d
    assert client.get(f"/v1/datasets/{d['id']}/preview?limit=2", headers=h).json() == [CHAT, CHAT]
    url = client.get(f"/v1/datasets/{d['id']}/download", headers=h).json()["url"]
    assert client.get(url).content == body


def test_deleting_project_removes_stored_files(client, make_user):
    from ancore_api.storage import get_storage

    h = make_user()
    d = _upload(client, h, _dataset(client, h)["id"], json.dumps(CHAT).encode())
    assert get_storage().exists(d["r2_key"])
    assert client.delete(f"/v1/projects/{d['project_id']}", headers=h).status_code == 204
    assert not get_storage().exists(d["r2_key"])


def test_bad_file_fails_with_line_number(client, make_user):
    h = make_user()
    d = _dataset(client, h)
    d = _upload(client, h, d["id"], (json.dumps(CHAT) + "\n{oops\n").encode())
    assert d["status"] == "failed" and "line 2" in d["error"] and d["row_count"] is None
    assert client.get(f"/v1/datasets/{d['id']}/preview", headers=h).status_code == 409


def test_finalize_before_upload_is_409(client, make_user):
    h = make_user()
    d = _dataset(client, h)
    assert client.post(f"/v1/datasets/{d['id']}/finalize", headers=h).status_code == 409


def test_tampered_or_wrong_method_link_is_refused(client, make_user):
    h = make_user()
    d = _dataset(client, h)
    url = client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"]
    assert client.put(url + "x", content=b"{}").status_code == 403
    assert client.get(url).status_code == 403  # an upload link can't download


def test_other_org_cannot_get_links(client, make_user):
    alice, bob = make_user("a@x.com", "a"), make_user("b@x.com", "b")
    d = _dataset(client, alice)
    assert client.post(f"/v1/datasets/{d['id']}/upload", headers=bob).status_code == 404


@mock_aws
def test_s3_backend_reads_and_presigns():
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="ancore")
    st = S3Storage(
        Settings(
            storage_backend="s3",
            s3_bucket="ancore",
            s3_region="us-east-1",
            s3_access_key_id="test",
            s3_secret_access_key="test",
        )
    )
    st.s3.put_object(Bucket="ancore", Key="datasets/x.jsonl", Body=b'{"a":1}\n{"a":2}\n')
    assert st.exists("datasets/x.jsonl")
    assert [ln.strip() for ln in st.iter_lines("datasets/x.jsonl")] == [b'{"a":1}', b'{"a":2}']
    assert "X-Amz-Signature" in st.upload_url("datasets/y.jsonl")
    st.delete("datasets/x.jsonl")
    assert not st.exists("datasets/x.jsonl")
