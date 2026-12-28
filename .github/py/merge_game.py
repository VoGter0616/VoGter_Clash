import os
import re
from datetime import datetime, timezone, timedelta
import requests

# 游戏规则源列表（补充了 Riot、Xbox 及 Epic 完整库）
game_urls = [
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Steam/Steam.list",
    "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/Clash/Ruleset/Epic.list",
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Nintendo/Nintendo.list",
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/EA/EA.list",
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Sony/Sony.list",
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Blizzard/Blizzard.list",
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Ubisoft/Ubisoft.list",
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Riot/Riot.list",
    "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Xbox/Xbox.list",
]

# 高优先级排除文件（剔除已在直连/CDN 中存在的 Steam 下载节点等冗余规则）
HIGHER_PRIORITY_FILES = [
    "rule/Merged/Direct_Merged.list",
    "rule/Merged/CDN_Merged.list",
    "rule/Clash/Synology_Proxy.list",
]

# 有效规则前缀白名单
VALID_PREFIXES = (
    "DOMAIN",
    "DOMAIN-SUFFIX",
    "DOMAIN-KEYWORD",
    "IP-CIDR",
    "IP-CIDR6",
    "PROCESS-NAME",
)


def get_beijing_time():
    """获取当前的北京时间字符串 (UTC+8)"""
    utc_now = datetime.now(timezone.utc)
    beijing_now = utc_now.astimezone(timezone(timedelta(hours=8)))
    return beijing_now.strftime("%Y-%m-%d %H:%M:%S")


def parse_rule_line(line):
    """清洗并规范化单行规则，统一为 TYPE,TARGET[,no-resolve]"""
    line = line.strip()
    if not line or line.startswith(("#", ";", "payload:", "-")):
        return None

    # 去除行内注释
    line = re.sub(r"\s+#.*$", "", line).strip()

    # 兼容 +.domain 简写
    if line.startswith("+."):
        domain = line[2:].strip().lower()
        return f"DOMAIN-SUFFIX,{domain}" if domain else None

    parts = [p.strip() for p in line.split(",") if p.strip()]
    if len(parts) < 2:
        return None

    rule_type = parts[0].upper()
    if rule_type not in VALID_PREFIXES:
        return None

    rule_val = parts[1].lower()
    extras = [p.lower() for p in parts[2:] if p.lower() == "no-resolve"]
    return ",".join([rule_type, rule_val] + extras)


def get_rule_key(rule):
    """提取核心匹配键（用于去重和冲突比对，忽略 no-resolve）"""
    parts = rule.split(",")
    return f"{parts[0]},{parts[1]}" if len(parts) >= 2 else rule


def load_exclude_keys(file_paths):
    """读取高优先级规则文件，生成需要排除的规则键集合"""
    keys = set()
    for path in file_paths:
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    rule = parse_rule_line(line)
                    if rule:
                        keys.add(get_rule_key(rule))
        except Exception as e:
            print(f"读取高优先级文件失败 {path}: {e}")
    return keys


def merge_game_rules():
    output_dir = "rule/Merged"
    output_filename = "Game_Merged.list"
    output_path = os.path.join(output_dir, output_filename)

    # 1. 读取旧文件用于比对新增数量
    old_rules = set()
    if os.path.exists(output_path):
        try:
            with open(output_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("- "):
                        line = line[2:].strip()
                    rule = parse_rule_line(line)
                    if rule:
                        old_rules.add(rule)
        except Exception as e:
            print(f"读取旧文件失败或旧文件不存在: {e}")

    # 2. 加载高优先级排除键
    exclude_keys = load_exclude_keys(HIGHER_PRIORITY_FILES)

    # 3. 抓取最新规则并执行去重与冲突剔除
    seen_keys = set()
    new_rules = set()
    removed_dedupe = 0

    for url in game_urls:
        try:
            response = requests.get(url, timeout=15)
            if response.status_code == 200:
                for line in response.text.splitlines():
                    rule = parse_rule_line(line)
                    if not rule:
                        continue
                    key = get_rule_key(rule)

                    if key in seen_keys or key in exclude_keys:
                        removed_dedupe += 1
                        continue

                    seen_keys.add(key)
                    new_rules.add(rule)
            else:
                print(f"拉取失败 [{response.status_code}]: {url}")
        except Exception as e:
            print(f"Error fetching {url}: {e}")

    # 4. 计算新增规则的数量
    added_count = len(new_rules - old_rules)

    # 5. 统计各类规则数量
    stats = {
        "DOMAIN": 0,
        "DOMAIN-KEYWORD": 0,
        "DOMAIN-SUFFIX": 0,
        "IP-CIDR": 0,
        "IP-CIDR6": 0,
        "OTHER": 0,
    }

    for rule in new_rules:
        parts = rule.split(",")
        if parts:
            rule_type = parts[0]
            if rule_type in stats:
                stats[rule_type] += 1
            else:
                stats["OTHER"] += 1

    total_count = len(new_rules)
    updated_at = get_beijing_time()

    # 6. 确保目录存在
    os.makedirs(output_dir, exist_ok=True)

    # 7. 写入文件（强制 newline="\n"）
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
        f.write(f"# DEDUPED/CONFLICTS: {removed_dedupe}\n")
        f.write(f"# NEWLY ADDED: {added_count}\n")
        f.write(f"# TOTAL: {total_count}\n\n")

        # 写入排序后的具体规则列表
        for rule in sorted(new_rules):
            f.write(f"{rule}\n")

    # 控制台日志
    print(
        f"游戏规则合并完成！\n"
        f"保存位置: {output_path}\n"
        f"更新时间: {updated_at}\n"
        f"去重/高优先级冲突剔除: {removed_dedupe} 条\n"
        f"当前总计: {total_count} 条 | 相比上次新增: {added_count} 条"
    )


if __name__ == "__main__":
    merge_game_rules()
