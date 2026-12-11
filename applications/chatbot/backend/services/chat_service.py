"""Serviço do chatbot corporativo de perguntas e respostas."""
from __future__ import annotations

from applications.chatbot.backend.analytics.service import AnalyticsService
from applications.chatbot.backend.config import Settings
from applications.chatbot.backend.contracts import ChatResponse
from applications.chatbot.backend.errors import ServiceError
from applications.chatbot.backend.services.bradesco_bridge import BradescoBridgeClient


class ChatService:
    """Mantém o chat separado da análise local dos PDFs."""

    def __init__(self, settings: Settings, bridge: BradescoBridgeClient):
        self.settings = settings
        self.bridge = bridge
        self.analytics = AnalyticsService(settings, bridge)

    def ask(self, question: str, mode: str = "corporativo") -> ChatResponse:
        """Roteia consultas de dados; preserva o Q&A sem reescrita quando selecionado."""
        if mode != "corporativo":
            result = self.analytics.ask(question, mode)
            if result is not None:
                return ChatResponse(**result)
        if not self.bridge.qa_configured:
            raise ServiceError(
                "O workflow corporativo de perguntas e respostas não está configurado.",
                503,
                code="CHAT_QA_NAO_CONFIGURADO",
                retryable=False,
            )
        answer = self.bridge.answer_question(question)
        return ChatResponse(
            resposta=answer,
            aviso="Resposta retornada pela API corporativa de perguntas e respostas. Confirme informações críticas nas fontes oficiais antes do uso profissional.",
        )
