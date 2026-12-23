"""LLM模块 - 评分和汇总"""

import asyncio
import json
import os
import re
import threading
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from src.markdown_utils import (
    normalize_str_list,
    parse_frontmatter,
    strip_outer_code_fence,
    strip_unparsed_frontmatter,
)


def load_prompt(prompt_path: str, **kwargs) -> str:
    """加载提示词模板并填充变量"""
    path = Path(prompt_path)
    if not path.exists():
        raise FileNotFoundError(f"提示词文件不存在: {prompt_path}")

    with open(path, "r", encoding="utf-8") as f:
        template = f.read()

    # 先把模板中的 {{ 和 }} 替换成占位符，避免与format冲突
    template = template.replace("{{", "\x00LEFT_BRACE\x00").replace(
        "}}", "\x00RIGHT_BRACE\x00"
    )

    # 一次扫描替换：逐个键替换会把文章里字面的 {context} 之类当成后面键的占位符再展开
    if kwargs:
        placeholder = re.compile("|".join(re.escape(f"{{{key}}}") for key in kwargs))
        template = placeholder.sub(lambda m: str(kwargs[m.group(0)[1:-1]]), template)

    # 恢复 {{ 和 }}
    template = template.replace("\x00LEFT_BRACE\x00", "{").replace(
        "\x00RIGHT_BRACE\x00", "}"
    )

    return template


_PROVIDERS = {
    "deepseek": {
        "baseUrl": "https://api.deepseek.com",
        "apiKeyName": "DEEPSEEK_API_KEY",
    },
    "claude": {"apiKeyName": "ANTHROPIC_API_KEY"},
}


def _setting(config: Dict, key: str) -> Optional[str]:
    """取 LLM 配置项:显式配置优先,否则用 provider 默认值;provider 非法则报错"""
    provider = config.get("provider")
    if provider not in _PROVIDERS:
        raise ValueError(
            f"不支持的 llm.provider: {provider!r}(可选: {' / '.join(_PROVIDERS)})"
        )
    return config.get(key) or _PROVIDERS[provider].get(key)


_secret_cache: Dict[Tuple[str, Optional[str], Optional[str]], str] = {}
_secret_lock = threading.Lock()


def _fetch_secret(
    secret_id: str, region: Optional[str], json_key: Optional[str] = None
) -> str:
    """同步取 Secrets Manager 密钥并在进程内缓存;加锁保证并发首次调用也只请求一次

    json_key=None: 纯文本密钥，直接返回 strip() 后的值。
    json_key 不为 None: 把 SecretString 当 JSON 对象解析，取 json_key 对应的值
    （值必须是非空字符串）。
    出错时抛 RuntimeError，信息里带密钥名和键名，绝不带密钥值。
    四种 JSON 解析错误信息不同：不是合法 JSON；不是 JSON 对象；没有这个键；该键的值不是非空字符串。
    """
    cache_key = (secret_id, region, json_key)
    with _secret_lock:
        if cache_key not in _secret_cache:
            try:
                import boto3

                client = boto3.client("secretsmanager", region_name=region)
                value = client.get_secret_value(SecretId=secret_id).get("SecretString")
            except Exception as exc:
                raise RuntimeError(
                    f"从 Secrets Manager 读取 {secret_id} 失败: {exc}"
                ) from exc
            if not value or not value.strip():
                raise RuntimeError(
                    f"Secrets Manager 中 {secret_id} 没有纯文本内容(仅支持纯文本密钥)"
                )
            if json_key is None:
                _secret_cache[cache_key] = value.strip()
            else:
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError:
                    raise RuntimeError(
                        f"Secrets Manager 中 {secret_id} 的内容不是合法 JSON"
                    )
                if not isinstance(parsed, dict):
                    raise RuntimeError(
                        f"Secrets Manager 中 {secret_id} 的 JSON 内容不是对象"
                    )
                if json_key not in parsed:
                    raise RuntimeError(
                        f"Secrets Manager 中 {secret_id} 的 JSON 对象没有键 {json_key!r}"
                    )
                key_val = parsed[json_key]
                if not isinstance(key_val, str) or not key_val.strip():
                    raise RuntimeError(
                        f"Secrets Manager 中 {secret_id} 的键 {json_key!r} 不是非空字符串"
                    )
                _secret_cache[cache_key] = key_val.strip()
        return _secret_cache[cache_key]


async def _resolve_api_key(config: Dict) -> str:
    """取 LLM 凭证,优先级:
    sso 开启 → 每次执行 apiKeyCommand 取 stdout(token 会过期,不缓存);
    配了 secretId → 从 Secrets Manager 取(进程内缓存);
    否则读环境变量
    """
    api_key_name = _setting(config, "apiKeyName")

    if config.get("sso"):
        command = config.get("apiKeyCommand")
        if not command:
            raise ValueError("llm.sso 已开启但未配置 apiKeyCommand")
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            detail = stderr.decode(errors="replace").strip()
            raise RuntimeError(
                f"apiKeyCommand 执行失败(exit {proc.returncode}): {detail}"
            )
        token = stdout.decode(errors="replace").strip()
        if not token:
            raise RuntimeError("apiKeyCommand 未输出任何内容")
        return token

    secret_id = config.get("secretId")
    if secret_id:
        region = config.get("awsRegion") or os.environ.get("AWS_REGION")
        json_key = config.get("secretKey")
        return await asyncio.to_thread(_fetch_secret, secret_id, region, json_key)

    api_key = os.environ.get(api_key_name)
    if not api_key:
        raise ValueError(f"未设置{api_key_name}环境变量")
    return api_key


RETRY_STATUSES = {429, 500, 502, 503, 504}
DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_MAX_RETRIES = 3
MAX_BACKOFF_SECONDS = 30


class _BadResponseError(Exception):
    """200 但内容不是预期的 JSON（常见于网关返回的登录页）；不重试，也不带原始异常的文字"""


class _TruncatedError(Exception):
    """finish_reason 是 length：正文被 max_tokens 截断；同样的输入重试只会再截断一次"""


class _HttpStatusError(Exception):
    """短语取自标准库而非服务端的 reason，响应体也不带：二者都可能被网关塞进 SSO 地址或 token"""

    def __init__(self, status: int):
        super().__init__(status)
        self.status = status
        try:
            phrase = HTTPStatus(status).phrase
        except ValueError:
            phrase = ""
        self.description = f"HTTP {status} {phrase}".strip()


def _request_limits(config: Dict) -> Tuple[float, int]:
    timeout = config.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError(f"llm.timeout_seconds 必须是正数: {timeout!r}")
    max_retries = config.get("max_retries", DEFAULT_MAX_RETRIES)
    if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
        raise ValueError(f"llm.max_retries 必须是不小于 0 的整数: {max_retries!r}")
    return timeout, max_retries


async def call_llm(
    prompt: str, config: Dict, response_format: Optional[Dict] = None
) -> str:
    """调用LLM API - deepseek / claude 均走OpenAI兼容接口"""
    base_url = _setting(config, "baseUrl")
    if not base_url:
        raise ValueError("未配置 llm.baseUrl")
    model = config.get("model")
    if not model:
        raise ValueError("未配置 llm.model")
    timeout, max_retries = _request_limits(config)
    api_key = await _resolve_api_key(config)

    import aiohttp

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
    }
    if config.get("max_tokens"):
        payload["max_tokens"] = config["max_tokens"]
    if response_format is not None:
        payload["response_format"] = response_format

    url = f"{base_url}/chat/completions"

    async def request_once() -> str:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json=payload) as resp:
                if resp.status != 200:
                    raise _HttpStatusError(resp.status)
                try:
                    data = await resp.json()
                    choice = data["choices"][0]
                    content = choice["message"]["content"]
                    finish_reason = choice.get("finish_reason")
                except (aiohttp.ClientError, ValueError, LookupError, TypeError):
                    raise _BadResponseError() from None
                if not isinstance(content, str):
                    raise _BadResponseError()
                if finish_reason == "length":
                    raise _TruncatedError()
                return content

    failure = ""
    for attempt in range(max_retries + 1):
        if attempt:
            await asyncio.sleep(min(2 ** (attempt - 1), MAX_BACKOFF_SECONDS))
        try:
            content = await asyncio.wait_for(request_once(), timeout)
        except _BadResponseError:
            raise RuntimeError("LLM API错误: 响应格式不符") from None
        except _TruncatedError:
            limit = config.get("max_tokens")
            if limit:
                detail, advice = f"llm.max_tokens={limit}", "请调大"
            else:
                detail, advice = "llm.max_tokens 未设置", "请设置或调大"
            raise RuntimeError(
                f"LLM API错误: 输出被截断(finish_reason=length, {detail})，{advice} llm.max_tokens"
            ) from None
        except _HttpStatusError as exc:
            failure = exc.description
            if exc.status not in RETRY_STATUSES:
                raise RuntimeError(f"LLM API错误: {failure}") from None
        except asyncio.TimeoutError:
            failure = f"请求超时({timeout}s)"
        except aiohttp.ClientError as exc:
            failure = f"连接失败({type(exc).__name__})"
        else:
            if response_format is None:
                content = strip_outer_code_fence(content)
            return content

    suffix = f"(已重试 {max_retries} 次)" if max_retries else ""
    raise RuntimeError(f"LLM API错误: {failure}{suffix}") from None


async def check_llm_available(config: Dict, timeout_seconds: int = 15) -> str:
    """启动时检查 LLM 接口可用性"""
    prompt = "Reply with OK only."

    try:
        response = await asyncio.wait_for(
            call_llm(prompt, config), timeout=timeout_seconds
        )
    except asyncio.TimeoutError as exc:
        raise RuntimeError(f"LLM可用性检查超时({timeout_seconds}s)") from exc
    except Exception as exc:
        raise RuntimeError(f"LLM可用性检查失败: {exc}") from exc

    response_text = response.strip()
    if not response_text:
        raise RuntimeError("LLM可用性检查返回空响应")

    return response_text


def _build_batch_prompt(
    entries: List[Dict], prompt_path: str = None, user_preferences: str = ""
) -> str:
    """构建批量评分prompt"""
    # 构建entries JSON列表（只包含必要字段）
    entries_for_llm = []
    for e in entries:
        entries_for_llm.append(
            {
                "link": e.get("link", ""),
                "title": e.get("title", "无标题"),
                "source": e.get("source", "未知来源"),
                "published": e.get("published", ""),
                "content": e.get("content", "")[:2000],  # 限制内容长度
            }
        )

    entries_json = json.dumps(entries_for_llm, ensure_ascii=False, indent=2)

    # 从文件加载提示词模板，如果未指定则使用默认路径
    if prompt_path is None:
        prompt_path = "prompts/score_batch.md"

    return load_prompt(
        prompt_path, entries_json=entries_json, user_preferences=user_preferences
    )


def _parse_llm_json_response(response: str) -> List[Dict]:
    """解析LLM返回的JSON响应"""
    text = response.strip()

    # 尝试去除markdown代码块
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]

    if text.endswith("```"):
        text = text[:-3]

    text = text.strip()

    # 尝试查找JSON数组
    if text.startswith("[") and text.endswith("]"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            print("⚠️ 直接解析JSON失败，尝试从文本中提取JSON数组")
            pass

    # 尝试从文本中提取JSON数组
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            print("⚠️ 从文本中提取JSON数组失败:", text)
            pass

    raise ValueError(f"无法从响应中解析JSON: {response[:200]}...")


def _parse_score_response(response: str) -> List[Dict]:
    """解析评分LLM响应。

    json_object 模式下应返回 {"items": [...]} 形式的对象;
    兼容直接数组与 markdown 包裹作为兜底路径。
    """
    text = response.strip()

    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    parsed = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        for pattern in (r"\{.*\}", r"\[.*\]"):
            match = re.search(pattern, text, re.DOTALL)
            if match:
                try:
                    parsed = json.loads(match.group())
                    break
                except json.JSONDecodeError:
                    continue

    if parsed is None:
        print(f"无法从响应中解析JSON: {response}")
        raise ValueError(f"无法从响应中解析JSON: {response[:200]}...")

    if isinstance(parsed, list):
        return parsed

    if isinstance(parsed, dict):
        for key in ("items", "results", "data", "scores"):
            if isinstance(parsed.get(key), list):
                return parsed[key]
        list_values = [v for v in parsed.values() if isinstance(v, list)]
        if len(list_values) == 1:
            return list_values[0]

    print(f"无法从响应中提取评分数组: {response}")
    raise ValueError(f"无法从响应中提取评分数组: {response[:200]}...")


def _split_entries_for_batch(
    entries: List[Dict], max_prompt_chars: int = 10000, user_preferences: str = ""
) -> List[List[Dict]]:
    """将entries分成多个批次，每批不超过max_prompt_chars字符"""
    if not entries:
        return []

    batches = []
    current_batch = []
    current_chars = 0

    # 预留prompt模板和JSON包装的空间
    overhead = len(_build_batch_prompt([], user_preferences=user_preferences)) + 500

    for entry in entries:
        # 估算该entry在JSON中的字符数
        entry_chars = len(
            json.dumps(
                {
                    "link": entry.get("link", ""),
                    "title": entry.get("title", "")[:100],
                    "source": entry.get("source", ""),
                    "published": entry.get("published", ""),
                    "content": entry.get("content", "")[:2000],
                },
                ensure_ascii=False,
            )
        )

        # 如果当前批次加上这个entry会超出限制，且当前批次不为空，则创建新批次
        if current_chars + entry_chars + overhead > max_prompt_chars and current_batch:
            batches.append(current_batch)
            current_batch = [entry]
            current_chars = entry_chars
        else:
            current_batch.append(entry)
            current_chars += entry_chars

    # 添加最后一个批次
    if current_batch:
        batches.append(current_batch)

    return batches


def _reconcile_batch_results(
    entries: List[Dict], results: List[Dict], batch_index: int
) -> Tuple[List[Dict], List[str]]:
    """对单批评分结果按 link 过滤，保留可回收结果"""
    entry_links = {entry.get("link") for entry in entries if entry.get("link")}
    matched_results = []
    result_links = set()

    for item in results:
        if not isinstance(item, dict):
            continue

        link = item.get("link")
        if link:
            result_links.add(link)
            if link in entry_links:
                matched_results.append(item)

    errors = []
    if len(results) != len(entries) or len(matched_results) != len(entries):
        missing_links = sorted(entry_links - result_links)
        error_message = (
            "批次{batch} 评分结果异常: 输入{input_count}, 返回{output_count}, "
            "匹配{matched_count}, 未评分链接({missing_count}): {missing}"
        ).format(
            batch=batch_index + 1,
            input_count=len(entries),
            output_count=len(results),
            matched_count=len(matched_results),
            missing_count=len(missing_links),
            missing=missing_links,
        )
        print(f"⚠️ {error_message}")
        errors.append(error_message)

    return matched_results, errors


async def _score_single_batch(
    entries: List[Dict],
    config: Dict,
    batch_index: int = 0,
    user_preferences: str = "",
) -> Tuple[List[Dict], List[str]]:
    """对单批entries进行评分"""
    # 从config获取批量评分提示词路径
    prompt_path = config.get("prompts", {}).get("score_batch", "prompts/score_batch.md")
    prompt = _build_batch_prompt(entries, prompt_path, user_preferences)

    try:
        response = await call_llm(
            prompt, config, response_format={"type": "json_object"}
        )
        results = _parse_score_response(response)

        if not isinstance(results, list):
            raise ValueError(f"LLM返回的不是数组: {type(results)}")

        return _reconcile_batch_results(entries, results, batch_index)

    except Exception as e:
        error_message = f"批次{batch_index + 1} 评分失败: {e}"
        print(f"⚠️ {error_message}")
        return [], [error_message]


async def score_batch(
    entries: List[Dict], config: Dict, user_preferences: str = ""
) -> Tuple[List[Dict], List[str]]:
    """
    批量评分 - 智能分批处理

    根据数据量自动决定分批策略：
    - 小批量：一次性发送
    - 大批量：分成多个批次并行处理
    """
    if not entries:
        return [], []

    # 获取分批配置
    max_prompt_chars = config.get("max_prompt_chars", 10000)
    max_concurrent_batches = config.get("max_concurrent_batches", 3)

    # 分批
    batches = _split_entries_for_batch(entries, max_prompt_chars, user_preferences)
    print(f"📦 分成 {len(batches)} 个批次评分 (共 {len(entries)} 条)")

    # 如果只有一批，直接处理
    if len(batches) == 1:
        scores, errors = await _score_single_batch(
            batches[0], config, batch_index=0, user_preferences=user_preferences
        )
        return _merge_scores(entries, scores), errors

    # 多批并行处理（限制并发数）
    semaphore = asyncio.Semaphore(max_concurrent_batches)

    async def score_with_limit(batch_index: int, batch: List[Dict]):
        async with semaphore:
            return await _score_single_batch(
                batch,
                config,
                batch_index=batch_index,
                user_preferences=user_preferences,
            )

    # 并发处理所有批次
    batch_tasks = [
        score_with_limit(batch_index, batch)
        for batch_index, batch in enumerate(batches)
    ]
    batch_results = await asyncio.gather(*batch_tasks)

    # 合并所有评分结果
    all_scores = []
    all_errors = []
    for scores, errors in batch_results:
        all_scores.extend(scores)
        all_errors.extend(errors)

    return _merge_scores(entries, all_scores), all_errors


def _merge_scores(entries: List[Dict], scores: List[Dict]) -> List[Dict]:
    """将评分结果合并到原始entries中"""
    # 构建link到score的映射
    score_map = {s.get("link"): s for s in scores if s.get("link")}

    merged = []
    for entry in entries:
        link = entry.get("link")
        score_data = score_map.get(link, {})

        # 确保 score 为整数类型
        score_value = score_data.get("score", entry.get("score"))
        if isinstance(score_value, str):
            try:
                score_value = int(score_value)
            except (ValueError, TypeError):
                score_value = 0

        merged.append(
            {
                **entry,
                "tags": score_data.get("tags", entry.get("tags", [])),
                "score": score_value,
                "summary": score_data.get("summary", entry.get("summary", "")),
            }
        )

    return merged


async def generate_immediate_push(
    entries: List[Dict], config: Dict, recent_push_context: str = ""
) -> Tuple[str, Optional[str]]:
    """生成即时推送内容

    Args:
        entries: 原始entries列表（调用方已筛选好高分条目）
        config: LLM配置
        recent_push_context: 近期推送上下文，用于去重
    """
    prompt_path = config.get("prompts", {}).get(
        "immediate_push", "prompts/immediate_push.md"
    )

    # 直接使用传入的entries，转为JSON格式传给prompt
    prompt = load_prompt(
        prompt_path,
        count=len(entries),
        entries=json.dumps(entries, ensure_ascii=False, indent=2),
        recent_push_context=recent_push_context,
    )

    try:
        return await call_llm(prompt, config), None
    except Exception as e:
        error_message = f"生成即时推送失败: {e}"
        print(f"⚠️ {error_message}")
        return "", error_message


async def compose_digest(
    entries: List[Dict],
    context: List[Dict],
    config: Dict,
    recent_push_context: str = "",
    user_preferences: str = "",
) -> str:
    """生成定时汇总推送内容

    Args:
        entries: 原始entries列表
        context: 历史碎片化信息（用于去重参考），只保留 title, published, tags, summary, source
        config: LLM配置
        recent_push_context: 近期汇总推送上下文，用于去重
    """
    prompt_path = config.get("prompts", {}).get("digest", "prompts/digest.md")

    # context 只保留必要字段，拼接成字符串
    context_text = []
    for c in context:
        tags_str = ", ".join(c.get("tags", [])) if c.get("tags") else ""
        context_text.append(
            f"[score: {c.get('score', 0)}] title:{c.get('title', '')}\n"
            f"published: {c.get('published', '')}\n"
            f"tags: {tags_str}\n"
            f"source: {c.get('source', '')}\n"
            f"summary: {c.get('summary', '')}"
        )

    prompt = load_prompt(
        prompt_path,
        count=len(entries),
        entries=json.dumps(entries, ensure_ascii=False, indent=2),
        context="\n\n".join(context_text),
        recent_push_context=recent_push_context,
        date=datetime.now().strftime("%Y-%m-%d"),
        user_preferences=user_preferences,
    )

    try:
        return await call_llm(prompt, config)
    except Exception:
        raise


async def summarize_github_trending(
    enriched_repos: List[Dict], config: Dict, user_preferences: str = ""
) -> Tuple[str, Optional[str]]:
    """GH 板块总结:从 enriched 候选中选 1-max_items + 写 markdown。不传历史上下文。"""
    prompt_path = config.get("prompts", {}).get(
        "section_github", "prompts/section_github.md"
    )
    max_items = (
        config.get("sections", {}).get("github_trending", {}).get("max_items", 3)
    )
    prompt = load_prompt(
        prompt_path,
        repos_json=json.dumps(enriched_repos, ensure_ascii=False, indent=2),
        max_items=max_items,
        user_preferences=user_preferences,
    )
    try:
        return await call_llm(prompt, config), None
    except Exception as e:
        msg = f"summarize_github_trending 失败: {e}"
        print(f"⚠️ {msg}")
        return "", msg


async def select_ai_related_hn(
    candidates: List[Dict], k: int, config: Dict, user_preferences: str = ""
) -> Tuple[List[str], Optional[str]]:
    """轻 LLM:从 HN 首页候选元数据中挑 k 个 AI 相关 id。

    输入候选只含 id/title/site/points/comments 字段(不含正文)。
    """
    prompt_path = config.get("prompts", {}).get(
        "section_hackernews_select", "prompts/section_hackernews_select.md"
    )
    slim = [
        {
            "id": c.get("id"),
            "title": c.get("title", ""),
            "site": c.get("site", ""),
            "points": c.get("points", 0),
            "comments": c.get("comments", 0),
        }
        for c in candidates
    ]
    prompt = load_prompt(
        prompt_path,
        k=k,
        candidates_json=json.dumps(slim, ensure_ascii=False, indent=2),
        user_preferences=user_preferences,
    )
    try:
        response = await call_llm(prompt, config)
    except Exception as e:
        msg = f"select_ai_related_hn 失败: {e}"
        print(f"⚠️ {msg}")
        return [], msg

    try:
        ids = _parse_llm_json_response(response)
    except ValueError as e:
        msg = f"select_ai_related_hn 解析失败: {e}"
        print(f"⚠️ {msg}")
        return [], msg

    if not isinstance(ids, list):
        return [], "select_ai_related_hn 返回非数组"
    return [str(x) for x in ids][:k], None


async def summarize_hackernews(
    enriched_stories: List[Dict], config: Dict
) -> Tuple[str, Optional[str]]:
    """对输入的 K 个 enriched stories 行文(K 由 select_k 决定)。不传历史上下文。"""
    prompt_path = config.get("prompts", {}).get(
        "section_hackernews", "prompts/section_hackernews.md"
    )
    prompt = load_prompt(
        prompt_path,
        stories_json=json.dumps(enriched_stories, ensure_ascii=False, indent=2),
    )
    try:
        return await call_llm(prompt, config), None
    except Exception as e:
        msg = f"summarize_hackernews 失败: {e}"
        print(f"⚠️ {msg}")
        return "", msg


async def generate_trend_insights(
    sections: Dict[str, str], config: Dict, user_preferences: str = ""
) -> Tuple[str, Optional[str]]:
    """输入三段成品,返回洞察段 markdown(含 frontmatter)。"""
    prompt_path = config.get("prompts", {}).get("insights", "prompts/insights.md")
    prompt = load_prompt(
        prompt_path,
        rss=sections.get("rss", ""),
        github=sections.get("github", ""),
        hackernews=sections.get("hackernews", ""),
        user_preferences=user_preferences,
    )
    try:
        return await call_llm(prompt, config), None
    except Exception as e:
        msg = f"generate_trend_insights 失败: {e}"
        print(f"⚠️ {msg}")
        return "", msg


def _frontmatter_title(meta: Dict) -> Optional[str]:
    """frontmatter 里的 title:非空白字符串才采用,其余(缺失 / 空 / 空白 / YAML 解析出的整数、布尔、日期、列表)返回 None。

    下游(main.py)拿 title 拼推送标题,必须是 str。
    """
    title = meta.get("title")
    return title if isinstance(title, str) and title.strip() else None


def parse_insights_with_metadata(llm_output: str, date: str) -> Tuple[str, Dict]:
    """解析 insights LLM 输出,返回 (insights_md, metadata)。

    metadata 字段:title / excerpt / seotitle / seodescription / lead / highlights /
    profile / date。缺失字段补默认值;title 不是非空白字符串时也用默认标题。
    """
    meta, body = parse_frontmatter(llm_output)
    insights_md = body if meta else strip_unparsed_frontmatter(llm_output)

    metadata = {
        "title": _frontmatter_title(meta) or f"📰 AI Daily 每日精选 | {date}",
        "excerpt": meta.get("excerpt", ""),
        "seotitle": meta.get("seotitle", ""),
        "seodescription": meta.get("seodescription", ""),
        "lead": meta.get("lead", ""),
        "highlights": normalize_str_list(meta.get("highlights")),
        "profile": "morning",
        "date": date,
    }
    return insights_md, metadata


def parse_digest_with_metadata(llm_output: str, date: str) -> Tuple[str, Dict]:
    """解析 digest LLM 输出,返回 (digest_md, metadata)。

    metadata 字段:title / lead / highlights / profile / date。
    无 frontmatter 或 title 不是非空白字符串时回退到 "🌙 AI Daily 晚报 | {date}" 标题。
    """
    meta, body = parse_frontmatter(llm_output)
    digest_md = body if meta else strip_unparsed_frontmatter(llm_output)

    metadata = {
        "title": _frontmatter_title(meta) or f"🌙 AI Daily 晚报 | {date}",
        "lead": meta.get("lead", ""),
        "highlights": normalize_str_list(meta.get("highlights")),
        "profile": "default",
        "date": date,
    }
    return digest_md, metadata


def parse_immediate_push_with_metadata(
    llm_output: str, default_title: str
) -> Tuple[str, Dict]:
    """解析即时推送 LLM 输出,返回 (body, metadata)。

    metadata 仅含 title / profile。title 是非空字符串才采用;没有 frontmatter、
    title 缺失 / 空白 / 不是字符串(如 `title: 2026`)时降级到旧式 `# ` 标题提取,
    再降级到 default_title。
    """
    meta, body = parse_frontmatter(llm_output)

    title = _frontmatter_title(meta)
    if title:
        return body, {"title": title, "profile": "hotspot"}

    # 兼容旧格式:从正文一级标题提取;frontmatter 合法但没有可用 title 时,这块也要切掉。
    # 只认正文开头的标题:不带 MULTILINE,否则代码块里的 `# 注释` 会被当成标题,它前面的内容全丢
    text = body if meta else strip_unparsed_frontmatter(llm_output)
    match = re.search(r"^\s*#\s+(.+?)\s*\n(.*)$", text, re.DOTALL)
    if match:
        return match.group(2).rstrip(), {
            "title": match.group(1).strip(),
            "profile": "hotspot",
        }

    return text, {"title": default_title, "profile": "hotspot"}
