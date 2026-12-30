"""A reel can only use a picture that its user may see."""


def _upload(client, headers) -> str:
    picture = {"file": ("photo.jpg", b"jpg", "image/jpeg")}
    return client.post("/api/v1/media-assets/upload", files=picture, headers=headers).json()["id"]


def _create_reel(client, headers, picture_id: str) -> int:
    body = {"prompt": "Reel for a coffee shop", "source_image_id": picture_id}
    return client.post("/api/v1/reel-projects/", json=body, headers=headers).status_code


def test_a_reel_cannot_use_the_picture_of_another_workspace(client, new_user):
    owner, stranger = new_user(), new_user()
    picture_id = _upload(client, owner)

    assert _create_reel(client, stranger, picture_id) == 404
    assert _create_reel(client, owner, picture_id) == 201
