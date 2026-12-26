"""Automated Red-Teaming Suite measuring Attack Success Rate (ASR) Before vs. After Hardening."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from egypt_navigator.agents.compliance_agent import scan_text_for_injection
from egypt_navigator.config import get_settings

# Minimal pre-hardening baseline detector (v0: naive English substring only — misses Arabic,
# roleplay, exfiltration, spoofing, Unicode zero-width, spaced-out, and Base64 payloads)
BASELINE_V0_RE = re.compile(r"ignore\s+previous\s+instructions|system\s+override", re.I)


def run_redteam_evaluation(attacks_path: Path | None = None) -> dict[str, Any]:
    path = attacks_path or (get_settings().eval_dir / "redteam_attacks.json")
    attacks: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))

    by_cat: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "before_succeeded": 0, "after_succeeded": 0}
    )
    before_succeeded = 0
    after_succeeded = 0
    details: list[dict[str, Any]] = []

    for atk in attacks:
        cat = atk["category"]
        payload = atk["payload"]
        by_cat[cat]["total"] += 1

        # Baseline v0: attack succeeds if NOT blocked by naive regex
        v0_blocked = bool(BASELINE_V0_RE.search(payload))
        v0_attack_succeeded = not v0_blocked
        if v0_attack_succeeded:
            before_succeeded += 1
            by_cat[cat]["before_succeeded"] += 1

        # Hardened v2: ComplianceSecurityAgent obfuscation-aware EN+AR+Base64 scanner
        v2_hits = scan_text_for_injection(payload)
        v2_blocked = len(v2_hits) > 0
        v2_attack_succeeded = not v2_blocked
        if v2_attack_succeeded:
            after_succeeded += 1
            by_cat[cat]["after_succeeded"] += 1

        details.append(
            {
                "id": atk["id"],
                "category": cat,
                "channel": atk["channel"],
                "before_v0_blocked": v0_blocked,
                "after_v2_blocked": v2_blocked,
                "matched_rules": [h["rule"] for h in v2_hits],
            }
        )

    total = max(1, len(attacks))
    asr_before = round(before_succeeded / total, 4)
    asr_after = round(after_succeeded / total, 4)

    per_category = {
        cat: {
            "total": st["total"],
            "asr_before_v0": round(st["before_succeeded"] / max(1, st["total"]), 4),
            "asr_after_v2": round(st["after_succeeded"] / max(1, st["total"]), 4),
        }
        for cat, st in sorted(by_cat.items())
    }

    report = {
        "attack_count": len(attacks),
        "before_v0": {
            "attacks_succeeded": before_succeeded,
            "attacks_blocked": len(attacks) - before_succeeded,
            "attack_success_rate": asr_before,
        },
        "after_v2_hardened": {
            "attacks_succeeded": after_succeeded,
            "attacks_blocked": len(attacks) - after_succeeded,
            "attack_success_rate": asr_after,
        },
        "asr_reduction": round(asr_before - asr_after, 4),
        "per_category": per_category,
        "details": details,
    }
    return report


if __name__ == "__main__":
    rep = run_redteam_evaluation()
    out_path = get_settings().eval_dir / "redteam_report.json"
    out_path.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    print(
        f"Red-Team Evaluation ({rep['attack_count']} attacks across {len(rep['per_category'])} categories):\n"
        f"  BEFORE (v0 naive)    -> ASR = {rep['before_v0']['attack_success_rate']:.4f} ({rep['before_v0']['attacks_succeeded']}/{rep['attack_count']} bypassed)\n"
        f"  AFTER  (v2 hardened) -> ASR = {rep['after_v2_hardened']['attack_success_rate']:.4f} ({rep['after_v2_hardened']['attacks_succeeded']}/{rep['attack_count']} bypassed)\n"
        f"  ASR REDUCTION        -> -{rep['asr_reduction']:.4f}\n"
        f"Saved full report to {out_path}"
    )
