from aeh.providers import ChatMessage, FakeProvider


def test_fake_provider_cycles_responses_and_records_arguments() -> None:
    provider = FakeProvider(model="custom-fake", responses=["one", "two"])
    messages = [ChatMessage("user", "input")]

    first = provider.complete(messages, max_tokens=20, temperature=0.3, seed=9)
    second = provider.complete(messages)
    third = provider.complete(messages)

    assert [first.text, second.text, third.text] == ["one", "two", "one"]
    assert provider.call_history == [
        (messages, 20, 0.3, 9),
        (messages, 512, 0.0, 42),
        (messages, 512, 0.0, 42),
    ]
    assert first.prompt_tokens == len("input") // 4
    assert first.completion_tokens == len("one") // 4
    assert provider.health()
    assert provider.describe() == {
        "provider": "fake",
        "model": "custom-fake",
        "base_url": "fake://local",
    }


def test_fake_provider_callable_echo_and_failure() -> None:
    callable_provider = FakeProvider(responses=lambda messages: messages[-1].content.upper())
    failed_provider = FakeProvider(fail_with=("TEST_FAILURE", "controlled failure"))

    assert callable_provider.complete([ChatMessage("user", "hello")]).text == "HELLO"
    failure = failed_provider.complete([ChatMessage("user", "hello")])
    assert failure.error == "TEST_FAILURE"
    assert failure.error_message == "controlled failure"
