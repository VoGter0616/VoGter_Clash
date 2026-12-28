import os
import re
from datetime import datetime, timedelta, timezone
import requests

# 1. 全局高危/误杀黑名单（精准匹配，忽略大小写）
BLACKLIST_BY_TARGET = {
    "Direct_Merged.list": {
        "DOMAIN-SUFFIX,akamaihd.net",
        "DOMAIN-SUFFIX,akamaized.net",
        "DOMAIN-KEYWORD,synology",      # 避免截胡 Synology_Proxy.list
    },
    "CDN_Merged.list": {
        "DOMAIN-SUFFIX,akamaihd.net",
        "DOMAIN-SUFFIX,akamaized.net",
    },
    "AI_Merged.list": {
        "DOMAIN,odc.officeapps.live.com",
        "DOMAIN,self.events.data.microsoft.com",
        "DOMAIN,location.microsoft.com",
    },
    "Proxy_Merged.list": set(),
}

# 2. 稳定的远程 AI 规则源地址
ai_urls = [
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Anthropic/Anthropic.list",
    "https://raw.githubusercontent.com/VoGter0616/VoGter_Clash/main/rule/Clash/Claude.list",
    "https://raw.githubusercontent.com/VoGter0616/VoGter_Clash/main/rule/Clash/Copilot.list",
]

# 3. 本地补丁域名
manual_ai_domains = [
    "+.perplexity.ai",
    "+.pplx.ai",
    "+.labs.perplexity.ai",
    "+.computer.perplexity.ai",
    "+.poe.com",
    "+.openrouter.ai",
]

VALID_PREFIXES = (
    "DOMAIN",
    "DOMAIN-SUFFIX",
    "DOMAIN-KEYWORD",
    "IP-CIDR",
    "IP-CIDR6",
    "PROCESS-NAME",
)


def get_beijing_time() -> str:
    """获取当前的北京时间字符串 (UTC+8)"""
    utc_now = datetime.now(timezone.utc)
    beijing_now = utc_now.astimezone(timezone(timedelta(hours=8)))
    return beijing_now.strftime("%Y-%m-%d %H:%M:%S")


def normalize_rule(line: str) -> str:
    """规范化规则：处理 +. 简写、去注释、去多余空格、统一为 TYPE,TARGET[,no-resolve]"""
    line = line.strip()
    if not line or line.startswith(("#", ";", "payload:", "-")):
        return ""

    # 去掉行内注释
    line = re.sub(r"\s+#.*$", "", line).strip()

    # 处理 +.domain 简写
    if line.startswith("+."):
        domain = line[2:].strip().lower()
        return f"DOMAIN-SUFFIX,{domain}" if domain else ""

    parts = [p.strip() for p in line.split(",") if p.strip()]
    if len(parts) < 2:
        return ""

    rule_type = parts[0].upper()
    if rule_type not in VALID_PREFIXES:
        return ""

    rule_val = parts[1].lower()
    extras = [p.lower() for p in parts[2:] if p.lower() == "no-resolve"]
    return ",".join([rule_type, rule_val] + extras)


def get_rule_key(rule: str) -> str:
    """提取核心匹配键（用于去重和黑名单比对，忽略 no-resolve）"""
    parts = rule.split(",")
    return f"{parts[0]},{parts[1]}" if len(parts) >= 2 else rule


def load_exclude_keys(file_paths: list[str]) -> set[str]:
    """读取高优先级规则文件，返回需要排除的规则键集合"""
    keys = set()
    for path in file_paths:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                norm = normalize_rule(line)
                if norm:
                    keys.add(get_rule_key(norm))
    return keys


def clean_and_dedupe_rules(
    raw_lines: list[str],
    target_filename: str,
    higher_priority_files: list[str] | None = None,
) -> tuple[list[str], int, int]:
    """执行黑名单剔除、自身去重、以及高优先级冲突剔除"""
    blacklist = {
        get_rule_key(normalize_rule(r))
        for r in BLACKLIST_BY_TARGET.get(target_filename, set())
    }
    exclude_keys = load_exclude_keys(higher_priority_files or [])

    seen_keys = set()
    result = []
    removed_blacklist = 0
    removed_dedupe = 0

    for line in raw_lines:
        norm = normalize_rule(line)
        if not norm:
            continue
        key = get_rule_key(norm)

        if key in blacklist:
            removed_blacklist += 1
            continue

        if key in seen_keys or key in exclude_keys:
            removed_dedupe += 1
            continue

        seen_keys.add(key)
        result.append(norm)

    return sorted(result), removed_blacklist, removed_dedupe


def merge_ai_rules():
    output_dir = "rule/Merged"
    output_filename = "AI_Merged.list"
    output_path = os.path.join(output_dir, output_filename)

    # 1. 读取旧文件用于增量比对
    old_rules = set()
    if os.path.exists(output_path):
        try:
            with open(output_path, "r", encoding="utf-8") as f:
                for line in f:
                    rule = normalize_rule(line)
                    if rule:
                        old_rules.add(rule)
        except Exception as e:
            print(f"读取旧文件失败: {e}")

    # 2. 汇总远程规则 + 本地补丁域名到 raw_lines
    raw_lines = []
    for url in ai_urls:
        try:
            response = requests.get(url, timeout=15)
            if response.status_code == 200:
                raw_lines.extend(response.text.splitlines())
            else:
                print(f"拉取失败 [{response.status_code}]: {url}")
        except Exception as e:
            print(f"Error fetching {url}: {e}")

    raw_lines.extend(manual_ai_domains)

    # 3. 统一清洗、剔除黑名单、并剔除已在更高优先级文件中存在的规则
    cleaned_list, n_blk, n_dup = clean_and_dedupe_rules(
        raw_lines,
        target_filename=output_filename,
        higher_priority_files=[
            "rule/Clash/OpenAI.list",
            "rule/Clash/Gemini.list",
        ],
    )

    new_rules = set(cleaned_list)
    added_count = len(new_rules - old_rules)

    # 4. 统计类型数量
    stats = {
        "DOMAIN": 0,
        "DOMAIN-KEYWORD": 0,
        "DOMAIN-SUFFIX": 0,
        "IP-CIDR": 0,
        "IP-CIDR6": 0,
        "OTHER": 0,
    }
    for rule in cleaned_list:
        rule_type = rule.split(",")[0]
        if rule_type in stats:
            stats[rule_type] += 1
        else:
            stats["OTHER"] += 1

    total_count = len(cleaned_list)
    updated_at = get_beijing_time()

    os.makedirs(output_dir, exist_ok=True)

    # 5. 写入规则列表文件（强制 UTF-8 + Unix \n 换行）
    with open(output_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# {output_filename.split('.')[0]}\n")
        f.write(f"# UPDATED: {updated_at} (UTC+8)\n")
        f.write(f"# DOMAIN: {stats['DOMAIN']}\n")
        f.write(f"# DOMAIN-KEYWORD: {stats['DOMAIN-KEYWORD']}\n")
        f.write(f"# DOMAIN-SUFFIX: {stats['DOMAIN-SUFFIX']}\n")
        f.write(f"# IP-CIDR: {stats['IP-CIDR']}\n")
        f.write(f"# IP-CIDR6: {stats['IP-CIDR6']}\n")
        if stats["OTHER"] > 0:
            f.write(f"# OTHER: {stats['OTHER']}\n")
        f.write(f"# REMOVED BLACKLIST: {n_blk}\n")
        f.write(f"# DEDUPED/CONFLICTS: {n_dup}\n")
        f.write(f"# NEWLY ADDED: {added_count}\n")
        f.write(f"# TOTAL: {total_count}\n\n")

        for rule in cleaned_list:
            f.write(f"{rule}\n")

    print(
        f"AI规则合并完成！\n"
        f"保存位置: {output_path}\n"
        f"更新时间: {updated_at}\n"
        f"黑名单剔除: {n_blk} 条 | 去重/冲突剔除: {n_dup} 条\n"
        f"当前总计: {total_count} 条 | 相比上次新增: {added_count} 条"
    )


if __name__ == "__main__":
    merge_ai_rules()
