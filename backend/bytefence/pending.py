"""空桩统一回包。"""


def cut_response(cut: int, title: str, detail: str = "待写", **extra) -> dict:
    body = {
        "pending": True,
        "cut": cut,
        "title": title,
        "detail": detail,
        "wrote": False,
    }
    body.update(extra)
    return body