# Contributing to Agent Carrier

English and Korean reports are welcome. 성공한 경우와 실패한 경우 모두 한국어로 제보하셔도 됩니다.

## Try one handoff

1. Follow the [quick start](README.md) or [한국어 안내](README.ko.md). Use the fictional stock example. A local simulation needs no agent account.
2. Pick a sender and a recipient. Record which roles were real apps, scripts or people. For a one-app test, the other side is a simulated responder.
3. Send one request. Have the recipient reply, then check the original conversation. Compare the answer and, when available, the verification word locally. A matching word verifies the exchange. Check the stock answer separately.
4. To test cancellation, start a fresh request and mark it resolved before the recipient answers. Check whether the recipient acknowledges it without repeating the work.

Count each follow-up prompt, click and approval. If you manually carried an answer between apps, mention that. A scheduled reminder alone does not prove a browser action ran. For scheduled tests, record which app actually opened the page and submitted the form.

## Report what happened

Choose **Issues → New issue → Agent compatibility report**. Use one report per setup. Include the app names in order, platform, date, last verified step and expected versus observed result. Report a simulation as a simulation, even if a script used a public HTTPS endpoint.

**Keep access details private.** Never include URLs, verification words, account details, cookies, tokens, personal information, prompts, transcripts, screenshots or raw logs in an issue or pull request. A test link can grant access. Describe errors in your own words. If a link leaks, stop the test and revoke the affected connection.

공개 글에는 개인정보, URL, 확인 단어, 계정 정보, 연결 문구, 대화 원문, 화면 캡처, 로그를 올리지 마세요. 실제 앱과 모의 실행을 구분하고, 마지막으로 확인한 단계와 직접 개입한 횟수를 적어 주세요.

## Submit a change

Keep changes focused. Check [PROTOCOL.md](PROTOCOL.md) for task behavior and [PROVIDERS.md](PROVIDERS.md) for app-specific instructions. For changes to the full app, install its dependencies as described in the README, then run the local tests in that environment.

```sh
python3 -m unittest discover -v
```

Describe the behavior you changed and the checks you ran. For a fix, add a regression test when possible. Keep the standalone demo usable with the Python standard library. Leave generated databases, credentials and test sessions out of the change.
