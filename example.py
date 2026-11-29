"""castpermit 示例：内存合成数据，单前台进程同步执行。

运行：python example.py
"""

import castpermit as cp
import fixtures


def main():
    sc = fixtures.main_scenario()
    result = cp.run(sc["zones"], sc["categories"], sc["events"],
                    sc["applications"], sc["version"])
    print("== 主场景（快照版本 1）规范输出 ==")
    print(cp.canonical_json(result))

    bf = fixtures.backfill_scenario()
    for version in (1, 2):
        out = cp.run(bf["zones"], bf["categories"], bf["events"],
                     bf["applications"], version)
        print(f"== 补录场景（快照版本 {version}）规范输出 ==")
        print(cp.canonical_json(out))


if __name__ == "__main__":
    main()
