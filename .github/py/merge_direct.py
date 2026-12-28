import os
import re
from datetime import datetime, timezone, timedelta
import requests

# 直连规则源列表
direct_urls = [
    "https://raw.githubusercontent.com/VoGter0616/VoGter_Clash/main/rule/Clash/Bank_CN.list",
    "https://raw.githubusercontent.com/VoGter0616/VoGter_Clash/main/rule/Clash/Xiaomi_IoT.list",
    "https://cdn.jsdelivr.net/gh/Aethersailor/Custom_OpenClash_Rules@main/rule/Custom_Direct_Classical_IP.yaml",
    "https://raw.githubusercontent.com/Aethersailor/Custom_OpenClash_Rules/main/rule/Custom_Direct_Domain.yaml",
]

# 黑名单：高危宽泛直连规则（避免误杀海外流媒体/商店及截胡群晖代理）
BLACKLIST_RULES = {
    "DOMAIN-SUFFIX,akamaihd.net",
    "DOMAIN-SUFFIX,akamaized.net",
    "DOMAIN-KEYWORD,synology",
}

# 高优先级排除文件（防止直连列表吞掉这些需要代理的精确规则）
HIGHER_PRIORITY_FILES = [
    "rule/Clash/Synology_Proxy.list",
]


def get_beijing_time():
    """获取当前的北京时间字符串 (UTC+8)"""
    utc_now = datetime.now(timezone.utc)
    beijing_now = utc_now.astimezone(timezone(timedelta(hours=8)))
    return beijing_now.strftime("%Y-%m-%d %H:%M:%S")


def clean_rule_line(line):
    """
    清洗并规范化单行规则，将 YAML 和 List 统一转为标准 List 文本：
    - 去除开头的 '-'、空格、单双引号及行内注释
    - 自动识别 '+.domain.com' -> 'DOMAIN-SUFFIX,domain.com'
    - 自动识别 '*keyword*' -> 'DOMAIN-KEYWORD,keyword'
    - 忽略 YAML 结构头（如 payload:）与注释行
    """
    line = line.strip()

    # 1. 过滤空行、注释行以及 YAML 根节点声明
    if not line or line.startswith(("#", ";", "//")) or line.startswith("payload:"):
        return None

    # 2. 去除 YAML 列表符 '-'
    if line.startswith("-"):
        line = line[1:].strip()

    # 3. 去除行内注释及包裹在规则外侧的单双引号
    line = re.sub(r"\s+#.*$", "", line).strip()
    line = line.strip("'\"")

    # 4. 再次判断去除符号后是否仍存在有效规则
    if not line or line.startswith(("#", ";")):
        return None

    # 5. 解析并规范化格式
    parts = [part.strip() for part in line.split(",") if part.strip()]

    # 5.1 标准 List 规则（如 IP-CIDR,1.1.1.1/32,no-resolve 或 DOMAIN-SUFFIX,qq.com）
    if len(parts) >= 2:
        rule_type = parts[0].upper()
        rule_val = parts[1].lower()
        extras = [p.lower() for p in parts[2:] if p.lower() == "no-resolve"]
        return ",".join([rule_type, rule_val] + extras)

    # 5.2 纯 YAML 域名文本（如 "+.00333118.com" 或 "*m-team*"）
    elif len(parts) == 1:
        domain = parts[0].lower()

        # 包含通配符 *，提取中间关键字转为 DOMAIN-KEYWORD
        if "*" in domain:
            keyword = domain.replace("*", "").strip()
            if keyword:
                return f"DOMAIN-KEYWORD,{keyword}"

        # 以 +. 或 . 开头，转为 DOMAIN-SUFFIX
        elif domain.startswith("+.") or domain.startswith("."):
            clean_domain = domain.lstrip("+.")
            if clean_domain:
                return f"DOMAIN-SUFFIX,{clean_domain}"

        # 其它无前缀纯域名，归类为精准域名 DOMAIN
        else:
            return f"DOMAIN,{domain}"

    return None


def get_rule_key(rule):
    """提取核心匹配键（用于去重、黑名单和冲突比对，忽略 no-resolve）"""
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
                    cleaned = clean_rule_line(line)
                    if cleaned:
                        keys.add(get_rule_key(cleaned))
        except Exception as e:
            print(f"读取高优先级文件失败 {path}: {e}")
    return keys


def merge_direct_rules():
    output_dir = "rule/Merged"
    output_path = os.path.join(output_dir, "Direct_Merged.list")

    # 1. 读取旧文件用于比对新增数量
    old_rules = set()
    if os.path.exists(output_path):
        try:
            with open(output_path, "r", encoding="utf-8") as f:
                for line in f:
                    cleaned = clean_rule_line(line)
                    if cleaned:
                        old_rules.add(cleaned)
        except Exception as e:
            print(f"读取旧文件失败或旧文件不存在: {e}")

    # 2. 准备黑名单键与高优先级排除键
    blacklist_keys = {get_rule_key(r.upper().split(",")[0] + "," + r.split(",")[1].lower()) for r in BLACKLIST_RULES}
    exclude_keys = load_exclude_keys(HIGHER_PRIORITY_FILES)

    # 3. 抓取并统一解析 YAML / List 规则，同步执行黑名单剔除与去重
    seen_keys = set()
    new_rules = set()
    removed_blacklist = 0
    removed_dedupe = 0

    for url in direct_urls:
        try:
            response = requests.get(url, timeout=15)
            if response.status_code == 200:
                for line in response.text.splitlines():
                    cleaned = clean_rule_line(line)
                    if not cleaned:
                        continue
                    key = get_rule_key(cleaned)

                    if key in blacklist_keys:
                        removed_blacklist += 1
                        continue

                    if key in seen_keys or key in exclude_keys:
                        removed_dedupe += 1
                        continue

                    seen_keys.add(key)
                    new_rules.add(cleaned)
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

    # 6. 确保输出目录存在
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    # 7. 写入文件（强制 newline="\n" 避免 CRLF 换行符引发 Subconverter 截断 Bug）
    with open(output_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("# Direct_Merged_List\n")
        f.write(f"# UPDATED: {updated_at} (UTC+8)\n")
        f.write(f"# DOMAIN: {stats['DOMAIN']}\n")
        f.write(f"# DOMAIN-KEYWORD: {stats['DOMAIN-KEYWORD']}\n")
        f.write(f"# DOMAIN-SUFFIX: {stats['DOMAIN-SUFFIX']}\n")
        f.write(f"# IP-CIDR: {stats['IP-CIDR']}\n")
        f.write(f"# IP-CIDR6: {stats['IP-CIDR6']}\n")
        if stats["OTHER"] > 0:
            f.write(f"# OTHER: {stats['OTHER']}\n")
        f.write(f"# REMOVED BLACKLIST: {removed_blacklist}\n")
        f.write(f"# DEDUPED/CONFLICTS: {removed_dedupe}\n")
        f.write(f"# NEWLY ADDED: {added_count}\n")
        f.write(f"# TOTAL: {total_count}\n\n")

        # 写入排序后的具体规则列表
        f.write("\n".join(sorted(new_rules)))
        f.write("\n")

    # 控制台日志
    print(
        f"直连规则合并完成！\n"
        f"更新时间: {updated_at}\n"
        f"黑名单剔除: {removed_blacklist} 条 | 去重/冲突剔除: {removed_dedupe} 条\n"
        f"当前总计: {total_count} 条 | 相比上次新增: {added_count} 条"
    )


if __name__ == "__main__":
    merge_direct_rules()
