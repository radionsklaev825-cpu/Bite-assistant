# -*- coding: utf-8 -*-

"""Клиент текстового ИИ Байта."""

import json
import ssl
import urllib.error
import urllib.request

import certifi


# После публикации Worker впиши сюда его HTTPS URL.
AI_ENDPOINT = "https://script.google.com/macros/s/AKfycbx2MqWpbC6Sk-DdLBehhA43bvkKJ3DywzqG_bBUqW5SWWn_26zyiVIyBoVPFHjnrG8/exec"


class AIClientError(Exception):
    pass


class AIClient:

    def __init__(self, endpoint=None, timeout=60):
        self.endpoint = (endpoint if endpoint is not None else AI_ENDPOINT).strip()
        self.timeout = timeout

    def chat(self, messages):
        if not self.endpoint.startswith("https://") or "PASTE_WORKER" in self.endpoint:
            raise AIClientError(
                "Сначала опубликуй Cloudflare Worker и вставь его HTTPS-адрес в client.py."
            )

        payload = json.dumps(
            {"messages": messages},
            ensure_ascii=False
        ).encode("utf-8")

        request = urllib.request.Request(
            self.endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json"
            },
            method="POST"
        )

        # Используем доверенные корневые сертификаты certifi.
        ssl_context = ssl.create_default_context(cafile=certifi.where())

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout,
                context=ssl_context
            ) as response:
                raw = response.read(512 * 1024)

        except urllib.error.HTTPError as exc:
            detail = exc.read(1200).decode("utf-8", errors="replace")
            raise AIClientError(
                "Сервер ответил HTTP %s: %s" % (exc.code, detail)
            )

        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AIClientError("Нет связи с сервером: %s" % exc)

        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise AIClientError("Сервер вернул некорректный ответ.")

        answer = data.get("reply") if isinstance(data, dict) else None
        if not isinstance(answer, str) or not answer.strip():
            raise AIClientError("В ответе сервера нет текста ответа.")

        return answer.strip()
