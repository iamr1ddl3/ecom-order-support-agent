"""
Always-on policy context vs on-demand retrieval: billed tokens and pass rate.

Runs the 13-ticket trajectory suite with AGENT_POLICY_MODE=retrieve and =all,
RUNS times each, logs the provider-reported usage of every API call, then runs
eval/judge.py once per mode and writes eval/results/POLICY_MODE.md.

    python -m eval.policy_mode_compare --provider openrouter
    python -m eval.policy_mode_compare --report-only   # rebuild the report from saved data
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import os
import statistics
import sys
from pathlib import Path

from dotenv import load_dotenv

import agent.harness
from agent.providers import PROVIDERS, get_provider
from eval import judge
from eval.trajectory_eval import load_tickets, run

MODES = ("retrieve", "all")
RUNS = 3
OUT = Path(__file__).parent / "results"
USAGE_CSV = OUT / "policy_mode_usage.csv"
RESULTS_JSON = OUT / "policy_mode_results.json"
REPORT = OUT / "POLICY_MODE.md"
FIELDS = ["ticket_id", "mode", "run", "call_index", "input_tokens", "output_tokens",
          "cached_tokens", "cache_write_tokens", "cost_usd", "system_chars", "model", "upstream"]

_ctx: dict = {}
_judge_costs: list = []


def _logging_provider(name=None):
    """The normal provider, with every create() call's usage written to the CSV."""
    provider = get_provider(name)
    inner = provider.create

    def create(system, messages, tools):
        resp = inner(system, messages, tools)
        u = resp.usage
        if not u:
            raise RuntimeError("provider returned no usage; refusing to record a blank row")
        if _ctx.get("phase") == "judge":
            _judge_costs.append(u.get("cost"))
            return resp
        _ctx["call_index"] += 1
        # Anthropic reports cache reads and writes outside input_tokens;
        # OpenAI-compatible prompt_tokens already includes them.
        extra = u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
        row = {
            "ticket_id": _ctx["ticket_id"], "mode": _ctx["mode"], "run": _ctx["run"],
            "call_index": _ctx["call_index"],
            "input_tokens": u["input"] + extra,
            "output_tokens": u["output"],
            "cached_tokens": u.get("cached_tokens", u.get("cache_read_input_tokens", "")),
            "cache_write_tokens": u.get("cache_creation_input_tokens", ""),
            "cost_usd": u.get("cost", ""),
            "system_chars": len(system),
            "model": u.get("model", ""), "upstream": u.get("upstream", ""),
        }
        with USAGE_CSV.open("a", newline="") as f:
            csv.DictWriter(f, FIELDS).writerow(row)
        return resp

    provider.create = create
    return provider


def measure(provider_name: str, max_cost: float) -> dict:
    OUT.mkdir(exist_ok=True)
    with USAGE_CSV.open("w", newline="") as f:
        csv.DictWriter(f, FIELDS).writeheader()
    data = {"provider": provider_name, "model": get_provider(provider_name)._model,
            "retrieval_backend": os.environ.get("RETRIEVAL_BACKEND") or "bm25",
            "runs": [], "judge": {}}
    errors = 0

    for mode in MODES:
        os.environ["AGENT_POLICY_MODE"] = mode
        for n in range(1, RUNS + 1):
            print(f"\n=== mode={mode} run={n} ===")
            for t in load_tickets():
                _ctx.update(phase="suite", ticket_id=t["id"], mode=mode, run=n, call_index=0)
                r = run(provider_name, [t])[0]
                data["runs"].append({"mode": mode, "run": n, "ticket_id": r.ticket_id,
                                     "passed": r.passed, "trajectory": r.trajectory,
                                     "failures": r.failures, "reply": r.reply})
                RESULTS_JSON.write_text(json.dumps(data, indent=2) + "\n")
                errors += any(f.startswith("agent raised") for f in r.failures)
                spent = sum(float(x["cost_usd"] or 0) for x in _rows())
                if errors >= 3 or spent > max_cost:
                    sys.exit(f"STOPPED: {errors} errored tickets, ${spent:.3f} spent (limit ${max_cost}).")

    for mode in MODES:
        os.environ["AGENT_POLICY_MODE"] = mode
        _ctx["phase"] = "judge"
        _judge_costs.clear()
        buf, argv = io.StringIO(), sys.argv
        sys.argv = ["judge", "--provider", provider_name]
        try:
            with contextlib.redirect_stdout(buf):
                code, error = judge.main(), None
        except Exception as exc:
            code, error = None, f"{type(exc).__name__}: {exc}"
        finally:
            sys.argv = argv
        (OUT / f"judge_{mode}.txt").write_text(buf.getvalue() + (f"\nERROR {error}\n" if error else ""))
        costs = [c for c in _judge_costs if c is not None]
        data["judge"][mode] = {"exit_code": code, "error": error,
                               "cost_usd": sum(costs) if costs else None}
        RESULTS_JSON.write_text(json.dumps(data, indent=2) + "\n")
        print(buf.getvalue())

    os.environ.pop("AGENT_POLICY_MODE", None)
    return data


def _rows() -> list[dict]:
    with USAGE_CSV.open(newline="") as f:
        return list(csv.DictReader(f))


def _judge_score(mode: str) -> str:
    path = OUT / f"judge_{mode}.txt"
    for line in path.read_text().splitlines() if path.exists() else []:
        if line.startswith("Mean grounding score:"):
            return line.split(":", 1)[1].split("(")[0].strip()
    return "not run"


def report(data: dict) -> str:
    rows, ids = _rows(), [t["id"] for t in load_tickets()]
    s = {}
    for m in MODES:
        calls = [r for r in rows if r["mode"] == m]
        res = [r for r in data["runs"] if r["mode"] == m]
        total = sum(int(r["input_tokens"]) for r in calls)
        cached = [int(r["cached_tokens"]) for r in calls if r["cached_tokens"] != ""]
        cost = [float(r["cost_usd"]) for r in calls if r["cost_usd"] != ""]
        s[m] = {
            "per_call": total / len(calls), "per_ticket": total / len(res),
            "calls": len(calls) / len(res), "n_calls": len(calls), "total": total,
            "output": sum(int(r["output_tokens"]) for r in calls),
            "cached": str(sum(cached)) if cached else "not reported",
            "passed": sum(r["passed"] for r in res), "n": len(res),
            "cost": sum(cost) if cost else None,
            "first": {i: statistics.mean(int(r["input_tokens"]) for r in calls
                                         if r["ticket_id"] == i and r["call_index"] == "1")
                      for i in ids if any(r["ticket_id"] == i for r in calls)},
        }
    a, r = s["all"], s["retrieve"]

    out = [
        "# Always-on policy context vs on-demand retrieval", "",
        f"Provider: `{data['provider']}`. Model requested: `{data['model']}`. "
        f"Model reported: {', '.join(sorted({f'`{x['model']}`' for x in rows}))}. "
        f"Upstream: {', '.join(sorted({x['upstream'] or 'not reported' for x in rows}))}. "
        f"Retrieval backend: `{data['retrieval_backend']}`. Temperature not set (provider default), max_tokens 1024.", "",
        "Token counts are the provider's reported usage, not a local tokenizer.", "",
        "## Summary", "", "| | retrieve | all |", "|---|---|---|",
    ]
    for label, f in [
        ("Mean input tokens per API call", lambda x: f"{x['per_call']:.1f}"),
        ("Mean input tokens per ticket", lambda x: f"{x['per_ticket']:.1f}"),
        ("Mean API calls per ticket", lambda x: f"{x['calls']:.2f}"),
        ("API calls, 3 runs", lambda x: str(x["n_calls"])),
        ("Total input tokens, 3 runs", lambda x: str(x["total"])),
        ("Total output tokens, 3 runs", lambda x: str(x["output"])),
        ("Cached input tokens", lambda x: x["cached"]),
        ("Trajectory pass rate", lambda x: f"{100 * x['passed'] / x['n']:.1f}% ({x['passed']}/{x['n']})"),
        ("Cost of suite runs (USD)", lambda x: f"{x['cost']:.4f}" if x["cost"] is not None else "not reported"),
    ]:
        out.append(f"| {label} | {f(r)} | {f(a)} |")
    out.append(f"| Judge grounding score (see limits) | {_judge_score('retrieve')} | {_judge_score('all')} |")

    out += ["", "## Difference (all minus retrieve)", "",
            "Percentages are the input tokens retrieval saves relative to `all`.", "",
            "| | tokens | percent |", "|---|---|---|"]
    for label, k in [("Per API call", "per_call"), ("Per ticket", "per_ticket"), ("Total, 3 runs", "total")]:
        d = a[k] - r[k]
        out.append(f"| {label} | {d:.1f} | {100 * d / a[k]:.2f}% |")

    out += ["", "## First-call input tokens per ticket", "",
            "Includes system prompt, user message and tool definitions. Only the policy text differs, "
            "so the difference is the added policy text.", "",
            "| ticket | retrieve | all | difference | passes retrieve | passes all |", "|---|---|---|---|---|---|"]
    flips = []
    for i in ids:
        p = {m: sum(x["passed"] for x in data["runs"] if x["mode"] == m and x["ticket_id"] == i) for m in MODES}
        if p["all"] != p["retrieve"]:
            flips.append(f"- {i}: retrieve {p['retrieve']}/{RUNS}, all {p['all']}/{RUNS}")
        rf, af = r["first"].get(i), a["first"].get(i)
        if rf is not None and af is not None:
            out.append(f"| {i} | {rf:.0f} | {af:.0f} | {af - rf:.0f} | {p['retrieve']}/{RUNS} | {p['all']}/{RUNS} |")

    out += ["", "## Tickets that flipped between modes", ""] + (flips or ["None."])
    fails = [f"- {x['mode']} run {x['run']} {x['ticket_id']}: {'; '.join(x['failures'])}"
             for x in data["runs"] if not x["passed"]]
    out += ["", "## Failures", ""] + (fails or ["None."])

    # Docs retrieved per ticket, and the first-call saving for tickets with that many.
    n_docs = {x["ticket_id"]: sum(step.startswith("retrieval:") for step in x["trajectory"])
              for x in data["runs"] if x["mode"] == "retrieve"}
    groups = []
    for n in sorted(set(n_docs.values())):
        g = [i for i in ids if n_docs.get(i) == n and i in r["first"] and i in a["first"]]
        if g:
            full = sum(a["first"][i] for i in g)
            pct = 100 * (full - sum(r["first"][i] for i in g)) / full
            groups.append(f"{n} doc{'' if n == 1 else 's'}: {len(g)} tickets ({', '.join(g)}), {pct:.1f}% fewer first-call input tokens")

    costs = [s[m]["cost"] for m in MODES] + [j.get("cost_usd") for j in data["judge"].values()]
    total_cost = f"${sum(costs):.4f}" if costs and all(c is not None for c in costs) else "not fully reported"
    out += ["", f"Total cost reported by the provider (suite and judge): {total_cost}.", "",
            "## Limits", "",
            "- 13 tickets, 6 short policy docs, one model, 3 runs.",
            "- The saving depends on how many docs retrieval returned, and tickets that retrieved nothing "
            f"raise the average. {'; '.join(groups)}.",
            "- On-demand missed a relevant policy on T06 (a late order). Nothing was retrieved, so the model "
            "never saw `shipping_delays.md`, and none of its 3 replies gave the compensation terms. In `all` "
            "mode, 2 of 3 replies did. T06 still passed in both modes because it only checks the order "
            "lookup, so equal pass rates do not show equal answer quality.",
            "- Retrieval steps come from the retriever, which runs the same way in both modes. The trajectory "
            "eval therefore cannot show whether an answer used the policy text correctly; only tool behaviour "
            "can change its result. Replies are saved in `policy_mode_results.json`.",
            "- `eval/judge.py` builds its reference from the ticket's doc and the retrieved docs only. In `all` "
            "mode, a correct claim taken from another doc can be marked unsupported, which biases against `all`.",
            "- The judge runs the agent once per ticket per mode, separately from the 3 suite runs.",
            "- No prompt-cache markers are sent. With caching on, the price of always-on text would differ.",
            ""]

    if "T13" in r["first"] and "T13" in a["first"]:
        d = a["first"]["T13"] - r["first"]["T13"]
        per = d / 6
        out += ["## Extrapolated: a 60-doc library", "",
                "Extrapolated, not measured. Assumes docs of the same size and top-2 retrieval.", "",
                f"- T13 retrieves nothing, so its first-call difference ({d:.0f} tokens) is about 6 docs "
                "minus the short 'no policy doc' line.",
                f"- Per doc: {d:.0f} / 6 = {per:.1f} tokens.",
                f"- All 60 docs: 60 x {per:.1f} = {60 * per:.0f} tokens per call.",
                f"- Top 2 docs: 2 x {per:.1f} = {2 * per:.0f} tokens per call.",
                f"- Difference: {58 * per:.0f} tokens per call.", ""]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Policy loading comparison.")
    ap.add_argument("--provider", choices=PROVIDERS, default="openrouter")
    ap.add_argument("--max-cost", type=float, default=3.0, help="stop if suite spend passes this (USD)")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    load_dotenv()
    agent.harness.get_provider = _logging_provider
    data = json.loads(RESULTS_JSON.read_text()) if args.report_only else measure(args.provider, args.max_cost)
    REPORT.write_text(report(data))
    print(REPORT.read_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
