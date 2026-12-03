from cryptography.fernet import Fernet, InvalidToken

from tracereq.domain.errors import ApplicationError


class FernetIntegrationCipher:
    def __init__(
        self, key: str, key_name: str, integration: str, unavailable: type[ApplicationError]
    ) -> None:
        self._key_name, self._integration, self._unavailable = key_name, integration, unavailable
        try:
            self._fernet = Fernet(key.encode()) if key else None
        except ValueError:
            raise ValueError(f'Некорректный {key_name}') from None

    def _cipher(self) -> Fernet:
        if self._fernet is None:
            raise self._unavailable(
                f'Администратору необходимо настроить {self._key_name} на сервере.'
            )
        return self._fernet

    def encrypt(self, value: str) -> str:
        return self._cipher().encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        try:
            return self._cipher().decrypt(value.encode()).decode()
        except (InvalidToken, UnicodeError):
            raise self._unavailable(
                f'Не удалось расшифровать подключение {self._integration}. Проверьте ключ сервера.'
            ) from None
