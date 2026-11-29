<!-- run 3: open-source suite, AgentBox v0.6.0, 2026-11-29, BEFORE the UTF-8 fix (one session lost events) -->
# Real-session benchmark

Claude Code sessions on practice repos. Ground truth: git blame over a shadow repository committed by a separate hook after every tool call and before every prompt (`bench/realbench/truth_hook.py`). Lines in one session are correlated, so the session-level figure is the more honest one.

**Lines:** 88/113 correct = 77.9% (95% CI 69.4% to 84.5%)  
**Sessions fully correct:** 4/5 (95% CI 38% to 96%)  
Excluded: 0 lines blame traces to the base (moved lines), 0 misaligned.

| who really wrote the line | lines | correct | wrong call | missed | false claim |
|---|---|---|---|---|---|
| Bash | 47 | 47 | 0 | 0 | 0 |
| Edit | 65 | 40 | 24 | 1 | 0 |
| outside agent | 1 | 1 | 0 | 0 | 0 |

| scenario | sessions | lines | correct | not correct |
|---|---|---|---|---|
| oss_feature | 1 | 39 | 39 | 0 |
| oss_long_session | 1 | 26 | 26 | 0 |
| oss_parallel_edits | 1 | 3 | 3 | 0 |
| oss_script_edit | 1 | 8 | 8 | 0 |
| oss_subagent | 1 | 37 | 12 | 25 |

## Lines AgentBox got wrong

| scenario | file:line | truth | AgentBox said | outcome | text |
|---|---|---|---|---|---|
| oss_subagent | tests/test_itsdangerous/test_encoding.py:7 | Edit | Bash | wrong_call | `from itsdangerous.encoding import is_url_safe` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:31 | Edit | unattributed | missed | `@pytest.mark.parametrize(` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:32 | Edit | Bash | wrong_call | `    ("value", "expect"),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:33 | Edit | Bash | wrong_call | `    (` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:34 | Edit | Bash | wrong_call | `        ("", True),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:35 | Edit | Bash | wrong_call | `        ("abcXYZ019-_", True),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:36 | Edit | Bash | wrong_call | `        ("YQ==", True),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:37 | Edit | Bash | wrong_call | `        ("YWI=", True),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:38 | Edit | Bash | wrong_call | `        ("YQ", True),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:39 | Edit | Bash | wrong_call | `        ("a+b", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:40 | Edit | Bash | wrong_call | `        ("a/b", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:41 | Edit | Bash | wrong_call | `        ("a b", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:42 | Edit | Bash | wrong_call | `        ("a.b", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:43 | Edit | Bash | wrong_call | `        ("a=b", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:44 | Edit | Bash | wrong_call | `        ("YQ===", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:45 | Edit | Bash | wrong_call | `        ("=", True),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:46 | Edit | Bash | wrong_call | `        ("===", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:47 | Edit | Bash | wrong_call | `        ("mañana", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:48 | Edit | Bash | wrong_call | `        ("無限", False),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:49 | Edit | Bash | wrong_call | `    ),` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:50 | Edit | Bash | wrong_call | `)` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:51 | Edit | Bash | wrong_call | `def test_is_url_safe(value, expect):` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:52 | Edit | Bash | wrong_call | `    assert is_url_safe(value) is expect` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:55 | Edit | Bash | wrong_call | `def test_is_url_safe_base64_output():` |
| oss_subagent | tests/test_itsdangerous/test_encoding.py:56 | Edit | Bash | wrong_call | `    assert is_url_safe(base64_encode(b"\xff\xfe\xfd??>>").decode("ascii"))` |
