from pathlib import Path

import pytest

from compendium.packs import (
    Appliance,
    PackError,
    load_appliance,
    load_pack,
    main,
    validate_appliance,
    validate_site_domain,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
PACK_YAML = REPO_ROOT / "packs" / "university" / "pack.yaml"
APPLIANCE_YAML = REPO_ROOT / "appliance.yaml"

VALID_PACK = """\
name: demo
class: content
version: 1
services: [demo]
ports:
  demo: 9000
hardware_floor:
  ram_gb: 1
  storage_gb: 5
state: []
depends: [hub]
content:
  channels: []
"""


def write_pack(tmp_path, text=VALID_PACK, name="demo"):
    pack_dir = tmp_path / "packs" / name
    pack_dir.mkdir(parents=True)
    path = pack_dir / "pack.yaml"
    path.write_text(text)
    return path


def test_load_real_pack_yaml():
    pack = load_pack(PACK_YAML)
    assert pack.name == "university"
    assert pack.klass == "content"
    assert pack.version == 1
    assert pack.services == ["kolibri"]
    assert pack.ports == {"kolibri": 8082}
    assert pack.hardware_floor == {"ram_gb": 2, "storage_gb": 20}
    assert pack.state == ["learner-records"]
    assert pack.depends == ["hub", "kiwix-serve"]
    assert pack.requires_content_at_first_boot is True
    channels = pack.content["channels"]
    assert channels == [
        {
            "id": "c9d7f950ab6b5a1199e3d6c10d7f0103",
            "lang": "en",
            "topics": ["biology", "arithmetic", "pre-algebra", "algebra-1"],
        },
        {
            "id": "c1f2b7e6ac9f56a2bb44fa7a48b66dce",
            "lang": "es",
            "topics": [
                "lecciones-de-biologia",
                "aritmetica",
                "prealgebra",
                "algebra-i",
            ],
        },
    ]


def test_load_real_appliance_yaml_is_valid():
    appliance = load_appliance(APPLIANCE_YAML)
    assert appliance.packs == ["university", "identity", "notify"]
    assert appliance.site_domain == "pilot.arca.internal"
    assert appliance.ram_gb == 4
    assert appliance.storage_gb == 40
    assert appliance.shape == "full"
    packs = {
        "university": load_pack(PACK_YAML),
        "identity": load_pack(REPO_ROOT / "packs" / "identity" / "pack.yaml"),
        "notify": load_pack(REPO_ROOT / "packs" / "notify" / "pack.yaml"),
    }
    report = validate_appliance(appliance, packs)
    assert report.refusals == []
    assert len(report.warnings) == 4
    assert all("does not enforce it yet" in w for w in report.warnings)


def test_unknown_pack_refused(tmp_path):
    appliance = Appliance(packs=["ghost"], ram_gb=4, storage_gb=40, shape="full")
    report = validate_appliance(appliance, {})
    assert len(report.refusals) == 1
    assert "ghost" in report.refusals[0]
    assert report.warnings == []


def test_bare_shape_refused_for_pack_requiring_content(tmp_path):
    pack = load_pack(write_pack(
        tmp_path, VALID_PACK + "requires_content_at_first_boot: true\n"
    ))
    appliance = Appliance(packs=["demo"], ram_gb=4, storage_gb=40, shape="bare")
    report = validate_appliance(appliance, {"demo": pack})
    assert len(report.refusals) == 1
    assert "demo" in report.refusals[0]
    assert "bare" in report.refusals[0]


def test_floor_exceeded_names_pack_need_and_target(tmp_path):
    pack = load_pack(write_pack(tmp_path))
    appliance = Appliance(packs=["demo"], ram_gb=4, storage_gb=16, shape="full")
    pack.hardware_floor["storage_gb"] = 20
    report = validate_appliance(appliance, {"demo": pack})
    assert len(report.refusals) == 1
    message = report.refusals[0]
    assert "demo" in message
    assert "20" in message
    assert "16" in message


def test_duplicate_ports_refused(tmp_path):
    first = load_pack(write_pack(tmp_path, VALID_PACK, name="one"))
    second = load_pack(write_pack(tmp_path, VALID_PACK.replace("demo", "two"), name="two"))
    appliance = Appliance(packs=["one", "two"], ram_gb=4, storage_gb=40, shape="full")
    report = validate_appliance(appliance, {"one": first, "two": second})
    assert len(report.refusals) == 1
    assert "9000" in report.refusals[0]
    assert "one" in report.refusals[0]
    assert "two" in report.refusals[0]


def test_missing_required_key_raises_pack_error(tmp_path):
    path = write_pack(tmp_path, "name: demo\nclass: content\n")
    with pytest.raises(PackError):
        load_pack(path)


def test_unknown_class_raises_pack_error(tmp_path):
    path = write_pack(tmp_path, VALID_PACK.replace("class: content", "class: weird"))
    with pytest.raises(PackError):
        load_pack(path)


def test_unknown_floor_key_raises_pack_error(tmp_path):
    path = write_pack(
        tmp_path, VALID_PACK.replace("ram_gb: 1", "ram_gbs: 1")
    )
    with pytest.raises(PackError, match="ram_gbs"):
        load_pack(path)


def test_port_65535_accepted(tmp_path):
    path = write_pack(tmp_path, VALID_PACK.replace("9000", "65535"))
    assert load_pack(path).ports == {"demo": 65535}


def test_unhashable_class_raises_pack_error(tmp_path):
    path = write_pack(tmp_path, VALID_PACK.replace("class: content", "class: [content]"))
    with pytest.raises(PackError):
        load_pack(path)


def test_unhashable_shape_raises_pack_error(tmp_path):
    path = tmp_path / "appliance.yaml"
    path.write_text("packs: []\nram_gb: 4\nstorage_gb: 40\nshape: [full]\n")
    with pytest.raises(PackError):
        load_appliance(path)


def test_invalid_appliance_shape_raises_pack_error(tmp_path):
    path = tmp_path / "appliance.yaml"
    path.write_text("packs: []\nram_gb: 4\nstorage_gb: 40\nshape: slim\n")
    with pytest.raises(PackError):
        load_appliance(path)


def test_validate_cli_accepts_the_real_repo_declaration(capsys):
    # The same check image/build-vm.sh's preflight runs before building.
    assert main(["validate", str(APPLIANCE_YAML), str(REPO_ROOT / "packs")]) == 0
    err = capsys.readouterr().err
    assert err.count("does not enforce it yet") == 4
    assert "refusal" not in err


def test_validate_cli_prints_refusals_and_fails(tmp_path, capsys):
    appliance = tmp_path / "appliance.yaml"
    appliance.write_text("packs: [ghost]\nram_gb: 4\nstorage_gb: 40\nshape: full\n")
    packs_dir = tmp_path / "packs"
    packs_dir.mkdir()
    assert main(["validate", str(appliance), str(packs_dir)]) == 1
    assert "ghost" in capsys.readouterr().err


def test_validate_cli_missing_appliance_file_fails_cleanly(tmp_path, capsys):
    packs_dir = tmp_path / "packs"
    packs_dir.mkdir()
    missing = tmp_path / "nope.yaml"
    assert main(["validate", str(missing), str(packs_dir)]) == 1
    assert "not found" in capsys.readouterr().err


SITE_DOMAIN_PACK = """\
name: demo
class: system
version: 1
services: [demo]
ports:
  demo: 9000
hardware_floor:
  ram_gb: 1
  storage_gb: 2
state: [credentials]
depends: [hub]
requires_site_domain: true
guarantees: [encryption-at-rest, backup]
content: {}
"""


def test_guarantees_warn_without_refusing(tmp_path):
    pack = load_pack(write_pack(tmp_path, SITE_DOMAIN_PACK))
    appliance = Appliance(
        packs=["demo"], ram_gb=4, storage_gb=40, shape="full",
        site_domain="id.arca-hospital.org",
    )
    report = validate_appliance(appliance, {"demo": pack})
    assert report.refusals == []
    assert (
        "pack 'demo' declares guarantee 'backup' "
        "but the appliance does not enforce it yet"
    ) in report.warnings
    assert (
        "pack 'demo' declares guarantee 'encryption-at-rest' "
        "but the appliance does not enforce it yet"
    ) in report.warnings


def test_guarantees_warning_exits_zero_and_prints_to_stderr(tmp_path, capsys):
    write_pack(tmp_path, SITE_DOMAIN_PACK)
    appliance = tmp_path / "appliance.yaml"
    appliance.write_text(
        "packs: [demo]\nram_gb: 4\nstorage_gb: 40\nshape: full\n"
        "site_domain: id.arca-hospital.org\n"
    )
    assert main(["validate", str(appliance), str(tmp_path / "packs")]) == 0
    err = capsys.readouterr().err
    assert "warning:" in err
    assert "backup" in err
    assert "refusal:" not in err


def test_site_domain_missing_refused_when_pack_requires_it(tmp_path):
    pack = load_pack(write_pack(tmp_path, SITE_DOMAIN_PACK))
    appliance = Appliance(packs=["demo"], ram_gb=4, storage_gb=40, shape="full")
    report = validate_appliance(appliance, {"demo": pack})
    assert len(report.refusals) == 1
    assert "demo" in report.refusals[0]
    assert "site_domain" in report.refusals[0]
    assert "deployer-controlled subdomain" in report.refusals[0]
    # The pack also declares guarantees; those still warn non-blocking.
    assert len(report.warnings) == 2


def test_site_domain_refusals_name_the_requiring_pack(tmp_path):
    pack = load_pack(write_pack(tmp_path, SITE_DOMAIN_PACK))
    appliance = Appliance(
        packs=["demo"], ram_gb=4, storage_gb=40, shape="full",
        site_domain="example.com",
    )
    report = validate_appliance(appliance, {"demo": pack})
    assert len(report.refusals) == 1
    assert "demo" in report.refusals[0]
    assert "example.com" in report.refusals[0]


@pytest.mark.parametrize(
    "domain",
    ["example.com", "example.org", "example.net", "co.uk", "org.uk", "ac.uk",
     "com.au", "co.jp", "test", "invalid", "localhost",
     "github.io", "gitlab.io", "pages.dev"],
)
def test_site_domain_denylist_refused_in_plain_language(domain):
    report = validate_site_domain(domain, True)
    assert len(report.refusals) == 1
    assert domain in report.refusals[0]
    assert report.warnings == []


def test_site_domain_subdomains_of_denylist_refused():
    report = validate_site_domain("login.example.com", True)
    assert len(report.refusals) == 1
    assert "example.com" in report.refusals[0]


@pytest.mark.parametrize(
    "domain",
    ["id.arca-hospital.org", "mail.clinic.example.io", "a.b-c.arca.org"],
)
def test_site_domain_valid_subdomain_accepted(domain):
    report = validate_site_domain(domain, True)
    assert report.refusals == []
    assert report.warnings == []


@pytest.mark.parametrize("domain", ["nodots", "onlyone"])
def test_site_domain_single_label_refused(domain):
    report = validate_site_domain(domain, True)
    assert len(report.refusals) == 1
    assert "site_domain" in report.refusals[0]


@pytest.mark.parametrize("domain", ["foo.123", "foo.c"])
def test_site_domain_bad_tld_refused(domain):
    report = validate_site_domain(domain, True)
    assert len(report.refusals) == 1
    assert domain in report.refusals[0]


@pytest.mark.parametrize("domain", ["bad_name.com", "UPPER.case.com", "foo..com"])
def test_site_domain_bad_characters_refused(domain):
    report = validate_site_domain(domain, True)
    assert len(report.refusals) == 1
    assert "site_domain" in report.refusals[0]


def test_site_domain_local_refused_with_passkeys():
    report = validate_site_domain("identity.arca.local", True)
    assert len(report.refusals) == 1
    assert "passkey" in report.refusals[0]
    assert report.warnings == []


def test_site_domain_local_accepted_with_passkey_limited_warning():
    report = validate_site_domain("identity.arca.local", False)
    assert report.refusals == []
    assert len(report.warnings) == 1
    assert "PASSKEY-LIMITED" in report.warnings[0]
    assert "password + TOTP only; passkeys will fail in Chromium" in report.warnings[0]


def test_load_appliance_reads_site_domain_and_passkeys(tmp_path):
    path = tmp_path / "appliance.yaml"
    path.write_text(
        "packs: []\nram_gb: 4\nstorage_gb: 40\nshape: full\n"
        "site_domain: id.arca-hospital.org\npasskeys: false\n"
    )
    appliance = load_appliance(path)
    assert appliance.site_domain == "id.arca-hospital.org"
    assert appliance.passkeys is False


def test_load_appliance_site_domain_defaults(tmp_path):
    path = tmp_path / "appliance.yaml"
    path.write_text("packs: []\nram_gb: 4\nstorage_gb: 40\nshape: full\n")
    appliance = load_appliance(path)
    assert appliance.site_domain is None
    assert appliance.passkeys is True


def test_load_pack_rejects_non_bool_requires_site_domain(tmp_path):
    path = write_pack(
        tmp_path, SITE_DOMAIN_PACK + "requires_site_domain: maybe\n"
    )
    with pytest.raises(PackError, match="requires_site_domain"):
        load_pack(path)


def test_load_pack_rejects_non_string_guarantee(tmp_path):
    path = write_pack(tmp_path, SITE_DOMAIN_PACK.replace(
        "guarantees: [encryption-at-rest, backup]", "guarantees: [true]"
    ))
    with pytest.raises(PackError, match="guarantees"):
        load_pack(path)


IDENTITY_PACK_YAML = REPO_ROOT / "packs" / "identity" / "pack.yaml"
NOTIFY_PACK_YAML = REPO_ROOT / "packs" / "notify" / "pack.yaml"


def test_load_real_identity_and_notify_pack_yaml():
    identity = load_pack(IDENTITY_PACK_YAML)
    assert identity.name == "identity"
    assert identity.klass == "system"
    assert identity.version == 1
    assert identity.services == ["kanidm", "arca-people"]
    assert identity.ports == {
        "kanidm-https": 8443,
        "kanidm-ldaps": 3636,
        "arca-people": 8084,
    }
    assert identity.hardware_floor == {"ram_gb": 1, "storage_gb": 2}
    assert identity.state == ["credentials", "identity-config"]
    assert identity.depends == ["hub"]
    assert identity.requires_site_domain is True
    assert identity.guarantees == ["encryption-at-rest", "backup"]
    assert identity.content == {}

    notify = load_pack(NOTIFY_PACK_YAML)
    assert notify.name == "notify"
    assert notify.klass == "system"
    assert notify.version == 1
    assert notify.services == ["arca-notify", "arca-notify-mda", "opensmtpd"]
    assert notify.ports == {"arca-notify": 8085, "smtp": 25, "submission": 587}
    assert notify.hardware_floor == {"ram_gb": 1, "storage_gb": 5}
    assert notify.state == ["dispatch-queue"]
    assert notify.depends == ["hub"]
    assert notify.requires_site_domain is False
    assert notify.guarantees == ["encryption-at-rest", "backup"]
    assert notify.content == {}
