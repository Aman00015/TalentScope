"""Bounded model operations, with fallback at provider-compatible boundaries."""

import json
import logging
from collections.abc import Callable, Sequence
from threading import Lock
from time import monotonic, sleep
from typing import Literal, TypeVar

import httpx
import httpx2
from groq import APIConnectionError, APITimeoutError
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import BaseModel, ValidationError

from app.config import Settings

logger = logging.getLogger(__name__)
Result = TypeVar("Result")
Model = TypeVar("Model", bound=BaseModel)
Problem = Literal[
    "network", "timeout", "quota", "access", "model", "service", "response", "unknown"
]
DESCRIPTION: dict[Problem, str] = {
    "network": "connection failed",
    "timeout": "request timed out",
    "quota": "rate limit or quota reached",
    "access": "authentication or access denied",
    "model": "request or model configuration rejected",
    "service": "provider temporarily unavailable",
    "response": "invalid model response",
    "unknown": "unexpected provider error",
}


class ProviderFailure(RuntimeError):
    """A safe error for an operation that could not complete."""

    def __init__(self, message: str, problem: Problem = "unknown") -> None:
        super().__init__(message)
        self.problem = problem

    @classmethod
    def exhausted(cls, operation: str, problems: dict[str, Problem]) -> "ProviderFailure":
        if not problems:
            return cls("Configure GOOGLE_API_KEY or GROQ_API_KEY before starting an analysis.")
        detail = ", ".join(
            f"{name.title()} ({DESCRIPTION[problem]})" for name, problem in problems.items()
        )
        kinds = set(problems.values())
        if kinds <= {"network", "timeout"}:
            guidance = "Check the backend's internet connection, then run the analysis again."
        elif kinds == {"quota"}:
            guidance = "Try again when your provider quota is available."
        elif kinds <= {"access", "model"}:
            guidance = "Check the configured API keys and model names."
        else:
            guidance = "Try again or check the backend provider logs."
        problem = next(iter(kinds)) if len(kinds) == 1 else "unknown"
        if "response" in kinds and kinds <= {"response", "quota"}:
            problem = "response"
        return cls(f"Could not complete {operation}. {detail}. {guidance}", problem)


def failure_status(error: Exception) -> int | None:
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    if isinstance(status, int):
        return status
    if error.__cause__:
        return failure_status(error.__cause__)
    return None


def failure_problem(error: Exception, status: int | None) -> Problem:
    if status == 429:
        return "quota"
    if status in (401, 403):
        return "access"
    if status in (408, 504):
        return "timeout"
    if status is not None and status >= 500:
        return "service"
    if isinstance(error, (ValidationError, OutputParserException)):
        return "response"
    body = getattr(error, "body", None)
    if status == 400 and isinstance(body, dict):
        details = body.get("error", body)
        if isinstance(details, dict) and details.get("code") in (
            "json_validate_failed",
            "tool_use_failed",
        ):
            return "response"
    if isinstance(
        error, (APITimeoutError, httpx.TimeoutException, httpx2.TimeoutException, TimeoutError)
    ):
        return "timeout"
    if isinstance(
        error, (APIConnectionError, httpx.TransportError, httpx2.TransportError, ConnectionError)
    ):
        return "network"
    if status is not None and 400 <= status < 500:
        return "model"
    if isinstance(error.__cause__, Exception):
        return failure_problem(error.__cause__, None)
    return "unknown"


class Models:
    def __init__(
        self, settings: Settings, providers: dict[str, BaseChatModel] | None = None
    ) -> None:
        self.attempts = settings.llm_attempts
        self._quota_until: dict[str, float] = {}
        self._quota_lock = Lock()
        self.models: dict[str, BaseChatModel] = {}
        if providers is not None:
            self.models = providers
            return
        if settings.google_api_key.get_secret_value():
            self.models["gemini"] = ChatGoogleGenerativeAI(
                model=settings.gemini_model,
                api_key=settings.google_api_key,
                timeout=settings.llm_timeout,
                max_retries=0,
                vertexai=False,
            )
        if settings.groq_api_key.get_secret_value():
            self.models["groq"] = ChatGroq(
                model=settings.groq_model,
                api_key=settings.groq_api_key,
                timeout=settings.llm_timeout,
                max_retries=0,
                temperature=0,
            )

    @property
    def providers(self) -> tuple[str, ...]:
        return tuple(self.models)

    def _invoke(self, name: str, operation: str, call: Callable[[], Result]) -> Result:
        for attempt in range(self.attempts):
            with self._quota_lock:
                if monotonic() < self._quota_until.get(name, 0):
                    raise ProviderFailure(f"{name.title()} is waiting for quota.", "quota")
            try:
                result = call()
                logger.info("Model operation %s succeeded via %s", operation, name)
                return result
            except Exception as error:
                status = failure_status(error)
                problem = failure_problem(error, status)
                logger.warning(
                    "Model operation %s failed via %s (%s, %s, status=%s, attempt=%d)",
                    operation,
                    name,
                    type(error).__name__,
                    problem,
                    status,
                    attempt + 1,
                )
                # Provider error payloads can contain request text or credentials.
                if problem == "quota":
                    headers = getattr(getattr(error, "response", None), "headers", {})
                    try:
                        delay = min(60.0, max(1.0, float(headers.get("retry-after", "15"))))
                    except (ValueError, TypeError):
                        delay = 15.0
                    with self._quota_lock:
                        self._quota_until[name] = max(
                            self._quota_until.get(name, 0), monotonic() + delay
                        )
                    break
                transient = status is None or status in (408, 409) or status >= 500
                if attempt + 1 == self.attempts or not (transient or problem == "response"):
                    break
                sleep(0.5 * 2**attempt)
        raise ProviderFailure(f"{name.title()} could not complete {operation}.", problem) from None

    def structured(
        self,
        operation: str,
        schema: type[Model],
        prompt: str,
        payload: object,
        validate: Callable[[Model], None] | None = None,
    ) -> Model:
        messages = [
            SystemMessage(content=prompt),
            HumanMessage(content=json.dumps(payload, ensure_ascii=False, default=str)),
        ]
        problems: dict[str, Problem] = {}
        for name, model in self.models.items():

            def call(model: BaseChatModel = model) -> Model:
                runnable = model.with_structured_output(schema, method="json_schema")
                result = schema.model_validate(runnable.invoke(messages))
                if validate:
                    try:
                        validate(result)
                    except ValueError as error:
                        raise OutputParserException(str(error)) from error
                return result

            try:
                return self._invoke(name, operation, call)
            except ProviderFailure as failure:
                problems[name] = failure.problem
        raise ProviderFailure.exhausted(operation, problems)

    def tool_turn(
        self,
        provider: str,
        tool: BaseTool,
        messages: Sequence[BaseMessage],
        *,
        required: bool,
    ) -> AIMessage:
        def call() -> AIMessage:
            choice = tool.name if required else "auto"
            result = self.models[provider].bind_tools([tool], tool_choice=choice).invoke(messages)
            if not isinstance(result, AIMessage) or result.invalid_tool_calls:
                raise OutputParserException("Invalid tool call")
            ids = [item.get("id") for item in result.tool_calls]
            if None in ids or len(set(ids)) != len(ids) or (required and not ids):
                raise OutputParserException("Missing or duplicate tool-call IDs")
            return result

        return self._invoke(provider, "jobs tool selection", call)
