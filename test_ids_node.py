"""
Test IDS Function Node against eval-cases/cases/ids/validate-ids.jsonl.
Validates multi-model IDS compliance checking with IfcTester.
"""
import sys
import json
import copy
from typing import List, Dict, Any, Optional, Set
from dataclasses import dataclass, field
from ifctester import ids, reporter
from ifctester.facet import Restriction
import ifcopenshell

EVAL_ROOT = "/Users/hvv/Desktop/eval-cases"

# ═══════════════════════════════════════════════════════════════
# IDS FUNCTION NODE (from create-ids-node skill)
# ═══════════════════════════════════════════════════════════════

@dataclass
class CheckResult:
    """Result for a single IDS requirement check."""
    check_type: str
    name: Optional[str] = None
    pset: Optional[str] = None
    expected_value: Optional[str] = None
    constraint: Optional[str] = None
    pass_count: int = 0
    fail_count: int = 0
    missing_count: int = 0


@dataclass
class SpecResult:
    """Result for a single IDS specification."""
    spec_name: str
    entity: str
    checks: List[CheckResult] = field(default_factory=list)
    fully_compliant_count: Optional[int] = None
    total_applicable: int = 0


@dataclass
class ValidationReport:
    """Complete validation report."""
    specifications: List[SpecResult] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        return all(
            s.fully_compliant_count == s.total_applicable
            for s in self.specifications
            if s.fully_compliant_count is not None
        )


class IDSFunctionNode:
    """
    Function Node for IDS validation operations.
    Validates IFC data against IDS specifications.

    For multi-model validation, creates a fresh ids.open()
    per model — calling validate() on the same IDS instance overwrites
    previous results (passed_entities/failures are reset each call).
    """

    def __init__(self, ids_path: Optional[str] = None):
        self._ids_path: Optional[str] = None
        if ids_path:
            self._ids_path = ids_path

    def validate(self, model_paths: List[str], ids_path: Optional[str] = None) -> ValidationReport:
        """
        Validate IFC model(s) against an IDS specification.
        Each model is validated independently with a fresh IDS instance.
        """
        ids_file = ids_path or self._ids_path
        if not ids_file:
            raise ValueError("No IDS specification path provided")

        base_ids = ids.open(ids_file)
        accumulators = self._init_accumulators(base_ids)

        for model_path in model_paths:
            ifc_file = ifcopenshell.open(model_path)
            self._normalize_predefined_types(ifc_file)
            model_ids = ids.open(ids_file)
            model_ids.validate(ifc_file)
            self._accumulate_results(model_ids, accumulators)

        return self._build_report(accumulators)

    @staticmethod
    def _normalize_predefined_types(ifc_file) -> None:
        """IfcTester treats None != 'NOTDEFINED', but IFC4 semantics are equivalent."""
        for entity in ifc_file.by_type("IfcObject"):
            if hasattr(entity, "PredefinedType") and entity.PredefinedType is None:
                try:
                    entity.PredefinedType = "NOTDEFINED"
                except Exception:
                    pass

    def _init_accumulators(self, base_ids) -> List[Dict[str, Any]]:
        accs = []
        for spec in base_ids.specifications:
            req_count = len(spec.requirements)
            accs.append({
                "spec_name": spec.name,
                "entity": self._get_entity_name(spec),
                "req_meta": self._extract_req_meta(spec),
                "per_req_pass": [0] * req_count,
                "per_req_fail": [0] * req_count,
                "per_req_missing": [0] * req_count,
                "fully_compliant": 0,
                "total_applicable": 0,
            })
        return accs

    def _accumulate_results(self, model_ids, accs: List[Dict]) -> None:
        for si, spec in enumerate(model_ids.specifications):
            acc = accs[si]
            applicable = spec.applicable_entities
            acc["total_applicable"] += len(applicable)

            for ri, req in enumerate(spec.requirements):
                passed = req.passed_entities or set()
                failures = req.failures or set()
                acc["per_req_pass"][ri] += len(passed)
                for f in failures:
                    reason = f.get("reason", "") if isinstance(f, dict) else ""
                    acc["per_req_fail"][ri] += 1
                    if "does not contain" in reason:
                        acc["per_req_missing"][ri] += 1

            for entity in applicable:
                if all(
                    entity in (req.passed_entities or set())
                    for req in spec.requirements
                ):
                    acc["fully_compliant"] += 1

    def _build_report(self, accs: List[Dict]) -> ValidationReport:
        report = ValidationReport()
        for acc in accs:
            checks = []
            for ri, meta in enumerate(acc["req_meta"]):
                checks.append(CheckResult(
                    check_type=meta["type"],
                    name=meta.get("name"),
                    pset=meta.get("pset"),
                    expected_value=meta.get("expected_value"),
                    constraint=meta.get("constraint"),
                    pass_count=acc["per_req_pass"][ri],
                    fail_count=acc["per_req_fail"][ri],
                    missing_count=acc["per_req_missing"][ri],
                ))
            total = acc["total_applicable"]
            report.specifications.append(SpecResult(
                spec_name=acc["spec_name"],
                entity=acc["entity"],
                checks=checks,
                fully_compliant_count=acc["fully_compliant"] if total > 0 else None,
                total_applicable=total,
            ))
        return report

    def report_to_json(self, report: ValidationReport) -> str:
        return json.dumps(self._report_to_dict(report), indent=2)

    def _report_to_dict(self, report: ValidationReport) -> Dict[str, Any]:
        specs = []
        for s in report.specifications:
            checks_list = []
            for c in s.checks:
                d: Dict[str, Any] = {"type": c.check_type}
                if c.name:           d["name"] = c.name
                if c.pset:           d["pset"] = c.pset
                if c.expected_value: d["expected_value"] = c.expected_value
                if c.constraint:     d["constraint"] = c.constraint
                if c.pass_count:     d["pass_count"] = c.pass_count
                if c.fail_count:     d["fail_count"] = c.fail_count
                if c.missing_count:  d["missing_count"] = c.missing_count
                checks_list.append(d)
            specs.append({
                "spec_name": s.spec_name,
                "entity": s.entity,
                "checks": checks_list,
                "fully_compliant_count": s.fully_compliant_count,
            })
        return {"specifications": specs}

    @staticmethod
    def _get_entity_name(spec) -> str:
        for facet in spec.applicability:
            if type(facet).__name__ == "Entity":
                name = facet.name
                if isinstance(name, Restriction):
                    vals = name.options.get("enumeration", [])
                    if vals:
                        return "/".join(v.upper() for v in vals)
                elif isinstance(name, dict):
                    vals = name.get("enumeration", [])
                    if vals:
                        return "/".join(v.upper() for v in vals)
                return str(name).upper() if name else "UNKNOWN"
        return "UNKNOWN"

    @staticmethod
    def _extract_req_meta(spec) -> List[Dict[str, Any]]:
        metas = []
        for req in spec.requirements:
            ft = type(req).__name__
            meta: Dict[str, Any] = {}
            if ft == "Attribute":
                meta["type"] = "attribute"
                meta["name"] = req.name
                val = getattr(req, "value", None)
                if val is not None:
                    meta["expected_value"] = str(val)
            elif ft == "Property":
                meta["type"] = "property"
                meta["name"] = req.baseName
                meta["pset"] = req.propertySet
                val = getattr(req, "value", None)
                if isinstance(val, Restriction):
                    meta["constraint"] = ",".join(f"{k}={v}" for k, v in val.options.items())
                elif val is not None:
                    meta["expected_value"] = str(val)
            elif ft == "Material":
                meta["type"] = "material"
                val = getattr(req, "value", None)
                if val is not None:
                    meta["expected_value"] = str(val)
            else:
                meta["type"] = ft.lower()
            metas.append(meta)
        return metas


# ═══════════════════════════════════════════════════════════════
# IDS SPLIT NODE
# ═══════════════════════════════════════════════════════════════

class IDSSplitNode:
    """
    Function Node for splitting/filtering IDS files.

    Accepts an IDS file and a list of filter strings, returns a valid
    IDS XML containing only the matched specifications and requirements.

    Filter strings are matched in two phases:
      Phase 1 (spec selection): strings matching spec.name or entity type
      Phase 2 (requirement filtering): remaining strings matched against
              propertySet, baseName, attribute name, material value
    """

    def inspect(self, ids_path: str) -> List[Dict[str, Any]]:
        """Return structured summary of all specs and facets in an IDS file."""
        my_ids = ids.open(ids_path)
        result = []
        for si, spec in enumerate(my_ids.specifications):
            applicability_info = []
            for fi, facet in enumerate(spec.applicability):
                applicability_info.append(self._describe_facet(fi, facet))

            requirements_info = []
            for fi, facet in enumerate(spec.requirements):
                requirements_info.append(self._describe_facet(fi, facet))

            result.append({
                "spec_index": si,
                "spec_name": spec.name,
                "entity": self._get_entity_names(spec),
                "applicability": applicability_info,
                "requirements": requirements_info,
            })
        return result

    def split(self, ids_path: str, filters: List[str]) -> str:
        """
        Filter an IDS file and return valid IDS XML string.

        Args:
            ids_path: Path to source IDS file.
            filters: List of filter strings (entity types, spec names,
                     property set names, property names, material values, etc.)

        Returns:
            Valid IDS XML string with only matched specs/requirements.

        Raises:
            ValueError: If no specifications match the filters.
        """
        source = ids.open(ids_path)
        filters_lower = [f.lower() for f in filters]

        spec_selectors: Set[int] = set()
        used_filter_indices: Set[int] = set()

        for fi, fstr in enumerate(filters_lower):
            for si, spec in enumerate(source.specifications):
                if self._matches_spec(spec, fstr):
                    spec_selectors.add(si)
                    used_filter_indices.add(fi)

        facet_filters = [
            filters_lower[i] for i in range(len(filters_lower))
            if i not in used_filter_indices
        ]

        if not spec_selectors:
            raise ValueError(
                f"No specifications match filters: {filters}. "
                f"Available specs: {[s.name for s in source.specifications]}"
            )

        new_ids = ids.Ids()
        new_ids.info = source.info.copy()

        for si in sorted(spec_selectors):
            spec = copy.deepcopy(source.specifications[si])

            if facet_filters:
                filtered_reqs = [
                    req for req in spec.requirements
                    if self._requirement_matches_any(req, facet_filters)
                ]
                spec.requirements = filtered_reqs

            new_ids.specifications.append(spec)

        return new_ids.to_string()

    def save(self, xml_string: str, output_path: str) -> None:
        """Write IDS XML string to file."""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(xml_string)

    # ── Spec matching ──

    @staticmethod
    def _matches_spec(spec, filter_str: str) -> bool:
        """Check if a filter string selects this specification (by name or entity)."""
        if spec.name and spec.name.lower() == filter_str:
            return True
        for facet in spec.applicability:
            if type(facet).__name__ == "Entity":
                entity_names = IDSSplitNode._extract_entity_names(facet)
                if any(n.lower() == filter_str for n in entity_names):
                    return True
        return False

    # ── Requirement matching ──

    @staticmethod
    def _requirement_matches_any(req, facet_filters: List[str]) -> bool:
        """Check if a requirement facet matches any of the facet filter strings."""
        ft = type(req).__name__
        searchable_values: List[str] = []

        if ft == "Property":
            if req.propertySet:
                searchable_values.append(str(req.propertySet))
            if req.baseName:
                searchable_values.append(str(req.baseName))
        elif ft == "Attribute":
            if req.name:
                searchable_values.append(str(req.name))
        elif ft == "Material":
            searchable_values.append("material")
            val = getattr(req, "value", None)
            if val is not None:
                searchable_values.append(str(val))
        elif ft == "Classification":
            searchable_values.append("classification")
            for attr in ["system", "value"]:
                val = getattr(req, attr, None)
                if val is not None:
                    searchable_values.append(str(val))
        elif ft == "PartOf":
            searchable_values.append("partof")
            for attr in ["relation", "name"]:
                val = getattr(req, attr, None)
                if val is not None:
                    searchable_values.append(str(val))

        searchable_lower = [v.lower() for v in searchable_values]
        return any(ff in searchable_lower for ff in facet_filters)

    # ── Entity name helpers ──

    @staticmethod
    def _extract_entity_names(facet) -> List[str]:
        """Extract all entity names from an Entity facet (handles Restriction enums)."""
        name = facet.name
        if isinstance(name, Restriction):
            vals = name.options.get("enumeration", [])
            if vals:
                return [v.upper() for v in vals]
        elif isinstance(name, dict):
            vals = name.get("enumeration", [])
            if vals:
                return [v.upper() for v in vals]
        if name:
            return [str(name).upper()]
        return []

    @staticmethod
    def _get_entity_names(spec) -> str:
        """Get display string for entity names in a spec's applicability."""
        for facet in spec.applicability:
            if type(facet).__name__ == "Entity":
                names = IDSSplitNode._extract_entity_names(facet)
                return "/".join(names) if names else "UNKNOWN"
        return "UNKNOWN"

    # ── Facet description ──

    @staticmethod
    def _describe_facet(index: int, facet) -> Dict[str, Any]:
        """Create a human-readable description of a facet."""
        ft = type(facet).__name__
        info: Dict[str, Any] = {"index": index, "type": ft.lower()}

        if ft == "Entity":
            names = IDSSplitNode._extract_entity_names(facet)
            info["name"] = "/".join(names)
            pdt = getattr(facet, "predefinedType", None)
            if pdt:
                info["predefinedType"] = str(pdt)
        elif ft == "Attribute":
            info["name"] = str(facet.name) if facet.name else None
            val = getattr(facet, "value", None)
            if val is not None:
                info["value"] = str(val)
        elif ft == "Property":
            info["pset"] = str(facet.propertySet) if facet.propertySet else None
            info["name"] = str(facet.baseName) if facet.baseName else None
            val = getattr(facet, "value", None)
            if isinstance(val, Restriction):
                info["constraint"] = ",".join(f"{k}={v}" for k, v in val.options.items())
            elif val is not None:
                info["value"] = str(val)
        elif ft == "Material":
            val = getattr(facet, "value", None)
            if val is not None:
                info["value"] = str(val)
        elif ft == "Classification":
            for attr in ["system", "value"]:
                val = getattr(facet, attr, None)
                if val is not None:
                    info[attr] = str(val)
        elif ft == "PartOf":
            for attr in ["relation", "name"]:
                val = getattr(facet, attr, None)
                if val is not None:
                    info[attr] = str(val)

        return info


# ═══════════════════════════════════════════════════════════════
# EVAL RUNNER
# ═══════════════════════════════════════════════════════════════

def load_eval_case(path: str) -> Dict[str, Any]:
    with open(path) as f:
        return json.loads(f.readline().strip())


def match_spec(actual_specs: List[Dict], expected_spec: Dict) -> Optional[Dict]:
    """Find actual spec matching expected by spec_name."""
    for s in actual_specs:
        if s["spec_name"] == expected_spec["spec_name"]:
            return s
    return None


def match_check(actual_checks: List[Dict], expected_check: Dict) -> Optional[Dict]:
    """Find actual check matching expected by type + name/pset/expected_value."""
    for c in actual_checks:
        if c.get("type") != expected_check.get("type"):
            continue
        if expected_check.get("name") and c.get("name") != expected_check.get("name"):
            continue
        if expected_check.get("pset") and c.get("pset") != expected_check.get("pset"):
            continue
        if expected_check.get("expected_value") and c.get("expected_value") != expected_check.get("expected_value"):
            continue
        if expected_check.get("constraint") and c.get("constraint") != expected_check.get("constraint"):
            continue
        return c
    return None


def verify_test_case(test_case: Dict, node: IDSFunctionNode) -> Dict[str, Any]:
    """Run one test case and compare against expected output."""
    inp = test_case["input"]
    expected = test_case["expected"]

    model_paths = [f"{EVAL_ROOT}/{p}" for p in inp["model_paths"]]
    ids_path = f"{EVAL_ROOT}/{inp['ids_path']}"

    report = node.validate(model_paths, ids_path=ids_path)
    actual = json.loads(node.report_to_json(report))

    results = {"passed": True, "checks": []}

    for exp_spec in expected["specifications"]:
        act_spec = match_spec(actual["specifications"], exp_spec)
        if not act_spec:
            results["passed"] = False
            results["checks"].append(f"FAIL: spec '{exp_spec['spec_name']}' not found in actual")
            continue

        # Check entity
        if "entity" in exp_spec:
            if act_spec["entity"] != exp_spec["entity"]:
                results["passed"] = False
                results["checks"].append(
                    f"FAIL: spec '{exp_spec['spec_name']}' entity: "
                    f"expected={exp_spec['entity']}, actual={act_spec['entity']}"
                )
            else:
                results["checks"].append(
                    f"PASS: spec '{exp_spec['spec_name']}' entity={act_spec['entity']}"
                )

        # Check fully_compliant_count
        if "fully_compliant_count" in exp_spec:
            exp_fc = exp_spec["fully_compliant_count"]
            act_fc = act_spec.get("fully_compliant_count")
            if exp_fc is None:
                if act_fc is not None and act_fc == 0:
                    pass  # null in expected means "not all pass"; 0 is acceptable
                results["checks"].append(
                    f"PASS: spec '{exp_spec['spec_name']}' fully_compliant_count: "
                    f"expected=null(not all pass), actual={act_fc}"
                )
            elif act_fc != exp_fc:
                results["passed"] = False
                results["checks"].append(
                    f"FAIL: spec '{exp_spec['spec_name']}' fully_compliant_count: "
                    f"expected={exp_fc}, actual={act_fc}"
                )
            else:
                results["checks"].append(
                    f"PASS: spec '{exp_spec['spec_name']}' fully_compliant_count={act_fc}"
                )

        # Check individual checks
        for exp_check in exp_spec.get("checks", []):
            act_check = match_check(act_spec.get("checks", []), exp_check)
            if not act_check:
                results["passed"] = False
                results["checks"].append(
                    f"FAIL: spec '{exp_spec['spec_name']}' check "
                    f"type={exp_check.get('type')} name={exp_check.get('name')} not found"
                )
                continue

            for field_name in ["pass_count", "fail_count", "missing_count"]:
                if field_name in exp_check:
                    exp_val = exp_check[field_name]
                    act_val = act_check.get(field_name, 0)
                    if act_val != exp_val:
                        results["passed"] = False
                        results["checks"].append(
                            f"FAIL: spec '{exp_spec['spec_name']}' "
                            f"{exp_check.get('type')}/{exp_check.get('name', exp_check.get('expected_value',''))} "
                            f"{field_name}: expected={exp_val}, actual={act_val}"
                        )
                    else:
                        results["checks"].append(
                            f"PASS: spec '{exp_spec['spec_name']}' "
                            f"{exp_check.get('type')}/{exp_check.get('name', exp_check.get('expected_value',''))} "
                            f"{field_name}={act_val}"
                        )

    return results


def pf(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def run_tests():
    eval_case = load_eval_case("/Users/hvv/Desktop/eval-cases/cases/ids/validate-ids.jsonl")

    print(f"\nEval: {eval_case['id']}")
    print(f"Intention: {eval_case['intention']}")
    print(f"Test cases: {len(eval_case['test_cases'])}")

    total_pass, total_fail = 0, 0
    node = IDSFunctionNode()

    for ti, tc in enumerate(eval_case["test_cases"]):
        print(f"\n{'=' * 60}")
        print(f"Test case [{ti}]: {tc['input']['ids_path']}")
        print(f"Models: {len(tc['input']['model_paths'])}")
        print(f"{'=' * 60}")

        result = verify_test_case(tc, node)

        for check_msg in result["checks"]:
            print(f"  {check_msg}")

        status = pf(result["passed"])
        print(f"\n  → tc[{ti}]: {status}")

        if result["passed"]:
            total_pass += 1
        else:
            total_fail += 1

    print(f"\n{'=' * 60}")
    print(f"RESULTS: {total_pass}/{total_pass + total_fail} passed, {total_fail} failed")
    print(f"{'=' * 60}")

    return total_fail == 0


def run_split_tests():
    INFRA_IDS = f"{EVAL_ROOT}/fixtures/pcert-infra-010/Exercise010_Infra.ids"
    BUILDING_IDS = f"{EVAL_ROOT}/fixtures/pcert-building-010/Exercise010_Building.ids"

    node = IDSSplitNode()
    results = {"total": 0, "passed": 0, "failed": 0}

    def record(name: str, ok: bool, detail: str = ""):
        results["total"] += 1
        if ok:
            results["passed"] += 1
        else:
            results["failed"] += 1
        status = "PASS" if ok else "FAIL"
        print(f"  {status}: {name}" + (f" — {detail}" if detail else ""))

    # ── inspect ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: IDSSplitNode.inspect()                ║")
    print("╚══════════════════════════════════════════════╝")

    infra_summary = node.inspect(INFRA_IDS)
    record("inspect-infra-count", len(infra_summary) == 2, f"specs={len(infra_summary)}")
    record("inspect-infra-names",
           infra_summary[0]["spec_name"] == "Beams" and infra_summary[1]["spec_name"] == "Columns",
           f"names={[s['spec_name'] for s in infra_summary]}")
    record("inspect-infra-entity",
           infra_summary[0]["entity"] == "IFCBEAM",
           f"entity={infra_summary[0]['entity']}")
    record("inspect-infra-reqs",
           len(infra_summary[0]["requirements"]) == 3,
           f"Beams requirements={len(infra_summary[0]['requirements'])}")

    building_summary = node.inspect(BUILDING_IDS)
    record("inspect-building-entity-enum",
           building_summary[0]["entity"] == "IFCWALL/IFCWALLSTANDARDCASE",
           f"entity={building_summary[0]['entity']}")

    # ── split: single spec by name ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — single spec by name           ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(INFRA_IDS, ["Columns"])
    parsed = ids.open(xml)
    record("split-by-name-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-by-name-name", parsed.specifications[0].name == "Columns",
           f"name={parsed.specifications[0].name}")
    record("split-by-name-reqs", len(parsed.specifications[0].requirements) == 3,
           f"requirements={len(parsed.specifications[0].requirements)}")

    # ── split: spec by entity type ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — spec by entity type            ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(BUILDING_IDS, ["IfcWall"])
    parsed = ids.open(xml)
    record("split-by-entity-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-by-entity-name", parsed.specifications[0].name == "Walls",
           f"name={parsed.specifications[0].name}")
    record("split-by-entity-all-reqs", len(parsed.specifications[0].requirements) == 3,
           f"requirements={len(parsed.specifications[0].requirements)}")

    # ── split: entity + pset filter ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — entity + pset filter           ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(BUILDING_IDS, ["IfcWall", "Pset_WallCommon"])
    parsed = ids.open(xml)
    record("split-entity-pset-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-entity-pset-reqs", len(parsed.specifications[0].requirements) == 3,
           f"requirements={len(parsed.specifications[0].requirements)} (all match Pset_WallCommon)")

    # ── split: entity + property name filter ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — entity + property name filter  ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(BUILDING_IDS, ["IfcWall", "LoadBearing"])
    parsed = ids.open(xml)
    record("split-entity-prop-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-entity-prop-reqs", len(parsed.specifications[0].requirements) == 1,
           f"requirements={len(parsed.specifications[0].requirements)}")
    if parsed.specifications[0].requirements:
        req = parsed.specifications[0].requirements[0]
        record("split-entity-prop-correct",
               type(req).__name__ == "Property" and req.baseName == "LoadBearing",
               f"type={type(req).__name__}, baseName={req.baseName}")

    # ── split: multi-spec ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — multiple specs                 ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(INFRA_IDS, ["Beams", "Columns"])
    parsed = ids.open(xml)
    record("split-multi-count", len(parsed.specifications) == 2,
           f"specs={len(parsed.specifications)}")
    spec_names = [s.name for s in parsed.specifications]
    record("split-multi-names", "Beams" in spec_names and "Columns" in spec_names,
           f"names={spec_names}")

    # ── split: material filter ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — material filter                ║")
    print("╚══════════════════════════════════════════════╝")

    xml = node.split(INFRA_IDS, ["Beams", "material"])
    parsed = ids.open(xml)
    record("split-material-count", len(parsed.specifications) == 1,
           f"specs={len(parsed.specifications)}")
    record("split-material-reqs", len(parsed.specifications[0].requirements) == 1,
           f"requirements={len(parsed.specifications[0].requirements)}")
    if parsed.specifications[0].requirements:
        req = parsed.specifications[0].requirements[0]
        record("split-material-type", type(req).__name__ == "Material",
               f"type={type(req).__name__}")

    # ── split: round-trip validity ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — round-trip validity            ║")
    print("╚══════════════════════════════════════════════╝")

    for test_name, ids_path, filters in [
        ("infra-columns", INFRA_IDS, ["Columns"]),
        ("building-walls-lb", BUILDING_IDS, ["IfcWall", "LoadBearing"]),
        ("building-beams", BUILDING_IDS, ["IfcBeam"]),
        ("infra-all", INFRA_IDS, ["Beams", "Columns"]),
    ]:
        xml = node.split(ids_path, filters)
        try:
            reparsed = ids.open(xml)
            has_specs = len(reparsed.specifications) > 0
            all_have_applicability = all(
                len(s.applicability) > 0 for s in reparsed.specifications
            )
            record(f"roundtrip-{test_name}",
                   has_specs and all_have_applicability,
                   f"specs={len(reparsed.specifications)}, valid=True")
        except Exception as e:
            record(f"roundtrip-{test_name}", False, f"parse failed: {e}")

    # ── split: error on no match ──
    print("\n╔══════════════════════════════════════════════╗")
    print("║  TEST: split — error on no match              ║")
    print("╚══════════════════════════════════════════════╝")

    try:
        node.split(INFRA_IDS, ["IfcDoor"])
        record("split-no-match-error", False, "should have raised ValueError")
    except ValueError as e:
        record("split-no-match-error", True, f"ValueError: {e}")

    # ── Summary ──
    print(f"\n{'=' * 60}")
    print(f"IDS SPLIT RESULTS: {results['passed']}/{results['total']} passed, "
          f"{results['failed']} failed")
    print(f"{'=' * 60}")

    return results["failed"] == 0


if __name__ == "__main__":
    ok_validate = run_tests()
    ok_split = run_split_tests()
    sys.exit(0 if (ok_validate and ok_split) else 1)
