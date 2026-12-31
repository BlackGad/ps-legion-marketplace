from legion.services.post.channels import SafeMissingError


class MissingSafe:
    def save(self, reference: str, key: str) -> None:
        raise SafeMissingError

    def read(self, reference: str) -> str | None:
        raise SafeMissingError

    def delete(self, reference: str) -> None:
        raise SafeMissingError
