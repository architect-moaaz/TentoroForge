"""A role's own sign-in rules (`security.signIn.roleRules`, 2026-12-08).

DITANS's staff sign in with an authenticator app, longer passwords checked
against known leaks and their own names, an eight-hour session that ends after
thirty idle minutes, an email from a new device and the super admins told when
a sign-in pauses — while professionals keep today's sign-in. The behaviour is
checked under node on the shipped files
(templates/runtime/__tests__/run-role-sign-in-tests.sh); this checks the
contract, what the projection writes (and that an app without rules projects
exactly what it did), that every app is given the pieces, and that the QR code
the browser draws is one a camera reads.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from services.blueprint.projection import project_sign_in, role_rules, sign_in_policy
from services.blueprint.service import _load_validator

ROOT = Path(__file__).resolve().parents[2]
FOUNDATION = ROOT / "templates/app-foundation"

STAFF_RULE = {
    "roles": ["ROLE-008", "ROLE-013"], "authenticator": "required", "backupCodes": 10,
    "passwordRules": {"minLength": 12, "maxLength": 128, "leakCheck": True, "notPersonal": True},
    "sessionMaxHours": 8, "idleMinutes": 30, "newDeviceAlert": True, "pauseAlertRoles": ["ROLE-008"],
}


def _doc(sign_in: dict | None = None) -> dict:
    return {
        "application": {"name": "Ditans Health"},
        "security": {"signIn": sign_in if sign_in is not None else {"password": True}},
        "roles": [{"id": "ROLE-001", "name": "Candidate"}, {"id": "ROLE-008", "name": "DITANS Operations"},
                  {"id": "ROLE-013", "name": "DITANS Support"}],
    }


# ── the contract ──

def _security_errors(sign_in: dict) -> list[str]:
    v = _load_validator()
    return [e.message for e in v.iter_errors({"security": {"signIn": sign_in}})
            if list(e.absolute_path)[:1] == ["security"]]


def test_the_contract_takes_role_rules_and_the_two_password_checks():
    assert _security_errors({"password": True, "roleRules": [STAFF_RULE, {**STAFF_RULE, "ssoSatisfiesAuthenticator": True}],
                             "passwordRules": {"minLength": 8, "leakCheck": True, "notPersonal": True}}) == []


def test_the_contract_refuses_what_it_does_not_name():
    assert any("unexpected" in e for e in _security_errors({"roleRules": [{**STAFF_RULE, "mfa": True}]}))
    assert _security_errors({"roleRules": [{**STAFF_RULE, "authenticator": "sometimes"}]})
    assert _security_errors({"roleRules": [{**STAFF_RULE, "backupCodes": 21}]})
    assert _security_errors({"roleRules": [{**STAFF_RULE, "roles": []}]})
    assert _security_errors({"roleRules": [{**STAFF_RULE, "roles": ["Staff"]}]}), "roles are ROLE ids"


def test_the_whole_contract_loads():
    _load_validator()


# ── what the projection writes ──

def test_no_rules_project_exactly_what_they_did(tmp_path):
    policy = sign_in_policy(_doc())
    assert "roleRules" not in policy and "appName" not in policy
    assert set(policy["passwordRules"]) == {"minLength", "maxLength", "upper", "lower", "number", "symbol"}
    project_sign_in(_doc(), tmp_path)
    text = (tmp_path / "src/lib/sign-in-policy.ts").read_text()
    assert ("export interface PasswordRules { minLength: number; maxLength: number; upper: boolean; lower: boolean; "
            "number: boolean; symbol: boolean }\n") in text
    assert ("export interface SignInPolicy { password: boolean; magicLink: boolean; sso: SsoEntry[]; verifyEmail?: boolean; "
            "verifyPath?: string; passwordRules?: PasswordRules }\n") in text
    assert "RoleRule" not in text and "leakCheck" not in text


def test_rules_are_projected_by_role_name(tmp_path):
    policy = sign_in_policy(_doc({"password": True, "roleRules": [STAFF_RULE, {"roles": ["ROLE-001"]}, {"roles": []}]}))
    staff, candidates = policy["roleRules"]
    assert staff["roles"] == ["DITANS Operations", "DITANS Support"]
    assert staff["pauseAlertRoles"] == ["DITANS Operations"]
    assert staff["passwordRules"] == {"minLength": 12, "maxLength": 128, "upper": False, "lower": False, "number": False,
                                      "symbol": False, "leakCheck": True, "notPersonal": True}
    assert (staff["sessionMaxHours"], staff["idleMinutes"], staff["newDeviceAlert"]) == (8, 30, True)
    assert candidates == {"roles": ["Candidate"], "authenticator": "off", "backupCodes": 10}, "defaults, and nothing unsaid"
    assert policy["appName"] == "Ditans Health"
    project_sign_in(_doc({"password": True, "roleRules": [STAFF_RULE]}), tmp_path)
    text = (tmp_path / "src/lib/sign-in-policy.ts").read_text()
    assert "export interface RoleRule {" in text and "roleRules?: RoleRule[]; appName?: string }" in text
    assert '"idleMinutes": 30' in text


def test_a_provider_stands_in_only_when_said():
    rules = role_rules([{"roles": ["A"], "authenticator": "required", "ssoSatisfiesAuthenticator": True},
                        {"roles": ["B"], "authenticator": "required", "ssoSatisfiesAuthenticator": False}])
    assert rules[0]["ssoSatisfiesAuthenticator"] is True and "ssoSatisfiesAuthenticator" not in rules[1]


def test_odd_values_are_kept_sane():
    rules = role_rules([{"roles": ["X"], "authenticator": "always", "backupCodes": 99, "idleMinutes": 0, "sessionMaxHours": True}])
    assert rules == [{"roles": ["X"], "authenticator": "off", "backupCodes": 20}]


def test_app_wide_checks_are_projected_only_when_said():
    p = sign_in_policy(_doc({"password": True, "passwordRules": {"minLength": 10, "leakCheck": True}}))
    assert p["passwordRules"]["leakCheck"] is True and "notPersonal" not in p["passwordRules"]


# ── every app is given the pieces ──

def test_every_app_gets_the_files_and_the_route():
    from services.smith import sync_app
    for rel in ("src/lib/sign-in-rules.ts", "src/lib/authenticator.ts", "src/lib/qr.ts"):
        assert (FOUNDATION / rel).is_file() and rel in sync_app.AUTH_FOUNDATION_FILES, rel
    assert ("api-auth-authenticator/route.ts", "src/app/api/auth/authenticator/route.ts") in sync_app.AUTH_ROUTES
    assert ("sensitive-crypto.ts", "src/lib/sensitive-crypto.ts") in sync_app.AUTH_APP_FILES
    injector = (ROOT / "services/runtime_injector.py").read_text()
    assert '("api-auth-authenticator/route.ts", "auth/authenticator/route.ts")' in injector
    from services.blueprint.assembly import SCAFFOLD_DEFAULTS
    assert "src/lib/qr.ts" in SCAFFOLD_DEFAULTS and "src/lib/sign-in-rules.ts" in SCAFFOLD_DEFAULTS


def test_the_new_columns_are_the_platforms_and_never_data():
    user = (FOUNDATION / "src/db/schema/user.ts").read_text()
    for col in ('authenticatorSecret: text("authenticator_secret")', 'authenticatorOn: boolean("authenticator_on")',
                'authenticatorBackupCodes: jsonb("authenticator_backup_codes")', 'lastSignInAt: timestamp("last_sign_in_at")',
                'knownDevices: jsonb("known_devices")', 'authenticatorLastStep: integer("authenticator_last_step")',
                'authenticatorFailures: integer("authenticator_failures")'):
        assert col in user, col
    engine = (ROOT / "templates/runtime/data-engine.ts").read_text()
    for c in ("authenticatorSecret", "authenticatorBackupCodes", "authenticatorLastStep", "authenticatorFailures", "knownDevices"):
        assert f'"{c}"' in engine.split("const SIGN_IN_COLUMNS")[1].split(";")[0], c
    assert '"authenticatorOn", "lastSignInAt"' in engine, "written only by the sign-in"


def test_an_apps_own_users_table_gains_the_columns_and_keeps_its_own():
    from services.schema_builder import merge_user_schema
    app = (FOUNDATION / "src/db/schema/user.ts").read_text().replace(
        '  createdAt: timestamp("created_at").defaultNow(),', '  role: text("role"),\n  createdAt: timestamp("created_at").defaultNow(),')
    old = "\n".join(l for l in app.splitlines() if "authenticator" not in l and "known_devices" not in l and "last_sign_in_at" not in l)
    merged = merge_user_schema(old)
    assert 'role: text("role")' in merged and 'authenticatorSecret: text("authenticator_secret")' in merged


def test_the_session_timer_is_mounted_only_where_a_rule_limits_sessions(tmp_path):
    from services.smith.sync_app import PROVIDERS, mount_session_limits
    app = tmp_path / "app"
    (app / "src/app").mkdir(parents=True)
    original = (FOUNDATION / "src/app/providers.tsx").read_text().replace(
        'import { SessionLimits } from "@/sdk/auth";\n', "").replace("      <SessionLimits />\n", "")
    (app / PROVIDERS).write_text(original)
    assert not mount_session_limits(app, _doc({"password": True, "roleRules": [{"roles": ["ROLE-008"], "authenticator": "required"}]}))
    assert (app / PROVIDERS).read_text() == original, "no limits: the file as it was"
    assert mount_session_limits(app, _doc({"password": True, "roleRules": [STAFF_RULE]}))
    text = (app / PROVIDERS).read_text()
    assert 'import { SessionLimits } from "@/sdk/auth";' in text
    assert text.index("<SessionLimits />") > text.index("<SessionProvider")
    assert not mount_session_limits(app, _doc({"password": True, "roleRules": [STAFF_RULE]})), "once"


def test_the_node_suites_pass():
    for script in ("run-role-sign-in-tests.sh", "run-sign-in-tests.sh", "run-password-rules-tests.sh"):  # authorize() included
        out = subprocess.run(["bash", str(ROOT / "templates/runtime/__tests__" / script)], capture_output=True, text=True, timeout=120)
        assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]


# ── the QR code is one a camera reads ──

QR_TEXTS = [
    "otpauth://totp/Ditans%20Health:nadia%40ditans.test?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Ditans+Health&algorithm=SHA1&digits=6&period=30",
    "otpauth://totp/A%20long%20issuer%20name%20Ltd:someone.with.a.long.name%40example-company.co.uk?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
    "&issuer=A+long+issuer+name+Ltd&algorithm=SHA1&digits=6&period=30",
    "hi", "x" * 300, "é ü 漢字 " + "a" * 40,
]


def test_the_qr_code_decodes(tmp_path):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    if not shutil.which("node"):
        pytest.skip("no node")
    script = tmp_path / "dump.mts"
    script.write_text(
        f'const {{ qrMatrix }} = await import({json.dumps(str(FOUNDATION / "src/lib/qr.ts"))});\n'
        f"const texts = {json.dumps(QR_TEXTS)};\n"
        'console.log(JSON.stringify(texts.map((t) => qrMatrix(t).map((r) => r.map((v) => (v ? 1 : 0)).join("")))));\n')
    out = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(script)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    for text, rows in zip(QR_TEXTS, json.loads(out.stdout)):
        m = np.array([[int(c) for c in r] for r in rows], dtype=np.uint8)
        img = np.pad(1 - m, 4, constant_values=1) * 255
        img = cv2.resize(img.astype(np.uint8), None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
        got, *_ = cv2.QRCodeDetector().detectAndDecode(img)
        assert got == text, (len(m), got)
