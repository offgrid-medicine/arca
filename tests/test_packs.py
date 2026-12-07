from pathlib import Path

import pytest

from compendium.packs import (
    Appliance,
    PackError,
    load_appliance,
    load_pack,
    main,
    validate_appliance,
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
    assert appliance.packs == ["university"]
    assert appliance.ram_gb == 4
    assert appliance.storage_gb == 40
    assert appliance.shape == "full"
    packs = {"university": load_pack(PACK_YAML)}
    assert validate_appliance(appliance, packs) == []


def test_unknown_pack_refused(tmp_path):
    appliance = Appliance(packs=["ghost"], ram_gb=4, storage_gb=40, shape="full")
    refusals = validate_appliance(appliance, {})
    assert len(refusals) == 1
    assert "ghost" in refusals[0]


def test_bare_shape_refused_for_pack_requiring_content(tmp_path):
    pack = load_pack(write_pack(
        tmp_path, VALID_PACK + "requires_content_at_first_boot: true\n"
    ))
    appliance = Appliance(packs=["demo"], ram_gb=4, storage_gb=40, shape="bare")
    refusals = validate_appliance(appliance, {"demo": pack})
    assert len(refusals) == 1
    assert "demo" in refusals[0]
    assert "bare" in refusals[0]


def test_floor_exceeded_names_pack_need_and_target(tmp_path):
    pack = load_pack(write_pack(tmp_path))
    appliance = Appliance(packs=["demo"], ram_gb=4, storage_gb=16, shape="full")
    pack.hardware_floor["storage_gb"] = 20
    refusals = validate_appliance(appliance, {"demo": pack})
    assert len(refusals) == 1
    message = refusals[0]
    assert "demo" in message
    assert "20" in message
    assert "16" in message


def test_duplicate_ports_refused(tmp_path):
    first = load_pack(write_pack(tmp_path, VALID_PACK, name="one"))
    second = load_pack(write_pack(tmp_path, VALID_PACK.replace("demo", "two"), name="two"))
    appliance = Appliance(packs=["one", "two"], ram_gb=4, storage_gb=40, shape="full")
    refusals = validate_appliance(appliance, {"one": first, "two": second})
    assert len(refusals) == 1
    assert "9000" in refusals[0]
    assert "one" in refusals[0]
    assert "two" in refusals[0]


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
    assert capsys.readouterr().err == ""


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
