# -*- coding: utf-8 -*-
"""[多产品平台] 应用包加载器测试（PoC 1）

覆盖:
- 真实应用包 apps/hello_world 的解析
- app_id 规范 / 目录名一致性
- 必填字段、文件存在性、权限命名空间、产品绑定模式 的校验
- discover_apps / load_apps 的发现与查找

对应方案: docs/platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md §6.2
"""
import pytest
import yaml

from meta.core.app_loader import (
    AppManifestError,
    discover_apps,
    get_apps_root,
    load_apps,
    load_manifest,
)


def _write_app(tmp_path, app_id, *, files=(), **overrides):
    """在 tmp_path 下造一个最小应用包, 返回其目录。"""
    app = {"id": app_id, "name": "示例应用", "version": "1.0.0"}
    app.update(overrides)
    app_dir = tmp_path / app_id
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "app.yaml").write_text(
        yaml.safe_dump({"app": app}, allow_unicode=True), encoding="utf-8"
    )
    for rel in files:
        p = app_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("placeholder", encoding="utf-8")
    return app_dir


class TestRealAppPackage:
    """验证真实的 apps/hello_world 应用包"""

    def test_load_hello_world_manifest(self):
        manifest = load_manifest(get_apps_root() / "hello_world")

        assert manifest.app_id == "hello_world"
        assert manifest.name == "示例应用"
        assert manifest.version == "1.0.0"

        # 派生属性（roadmap §6.7 路由命名空间）
        assert manifest.route_prefix == "/api/v1/apps/hello_world"
        assert manifest.frontend_prefix == "/app/hello_world"

        # 权限命名空间与产品绑定（roadmap §6.2）
        assert manifest.permission_namespace == "hello_world"
        assert manifest.product_binding.mode == "fixed"
        assert manifest.product_binding.product_code == "HELLO"

        # 声明的资源真实存在
        assert len(manifest.schemas) == 1
        assert manifest.schema_paths()[0].is_file()
        assert manifest.blueprint_paths()[0].is_file()

        assert manifest.database_file == "data/hello_world.db"

    def test_discover_apps_finds_hello_world(self):
        assert "hello_world" in discover_apps()

    def test_load_apps_by_id(self):
        manifests = load_apps(["hello_world"])
        assert len(manifests) == 1
        assert manifests[0].app_id == "hello_world"

    def test_load_apps_missing_id_raises(self):
        with pytest.raises(AppManifestError, match="未找到应用"):
            load_apps(["no_such_app"])

    def test_discover_skips_underscore_dirs(self, tmp_path):
        _write_app(tmp_path, "real_app")
        _write_app(tmp_path, "_template_app")  # 下划线开头应被跳过
        found = discover_apps(tmp_path)
        assert list(found) == ["real_app"]


class TestManifestValidation:
    """app.yaml 校验规则"""

    def test_manifest_file_absent(self, tmp_path):
        empty = tmp_path / "no_manifest"
        empty.mkdir()
        with pytest.raises(AppManifestError, match="未找到描述符"):
            load_manifest(empty)

    def test_missing_required_field(self, tmp_path):
        app_dir = tmp_path / "app_missing"
        app_dir.mkdir()
        (app_dir / "app.yaml").write_text(
            yaml.safe_dump({"app": {"id": "app_missing"}}, allow_unicode=True),
            encoding="utf-8",
        )
        with pytest.raises(AppManifestError, match="name"):
            load_manifest(app_dir)

    def test_invalid_app_id_rejected(self, tmp_path):
        # 含连字符 → 不符合 app_id 规范（ID 会被用作路由/DB/权限前缀）
        app_dir = _write_app(tmp_path, "app-x")
        with pytest.raises(AppManifestError, match="不符合规范"):
            load_manifest(app_dir)

    def test_app_id_must_match_dirname(self, tmp_path):
        app_dir = _write_app(tmp_path, "app_dir_name")
        (app_dir / "app.yaml").write_text(
            yaml.safe_dump(
                {"app": {"id": "app_other", "name": "x", "version": "1.0.0"}},
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        with pytest.raises(AppManifestError, match="目录名"):
            load_manifest(app_dir)

    def test_declared_file_missing(self, tmp_path):
        app_dir = _write_app(tmp_path, "app_s", schemas=["schemas/nope.yaml"])
        with pytest.raises(AppManifestError, match="不存在"):
            load_manifest(app_dir)

    def test_permission_namespace_must_equal_app_id(self, tmp_path):
        app_dir = _write_app(tmp_path, "app_ns", permission_namespace="other_ns")
        with pytest.raises(AppManifestError, match="permission_namespace"):
            load_manifest(app_dir)


class TestProductBinding:
    """产品绑定模式（roadmap §6.2 的 3 条不变量）"""

    def test_fixed_requires_product_code(self, tmp_path):
        app_dir = _write_app(tmp_path, "app_pb", product_binding={"mode": "fixed"})
        with pytest.raises(AppManifestError, match="product_code"):
            load_manifest(app_dir)

    def test_multi_needs_no_product_code(self, tmp_path):
        app_dir = _write_app(tmp_path, "app_multi", product_binding={"mode": "multi"})
        manifest = load_manifest(app_dir)
        assert manifest.product_binding.mode == "multi"
        assert manifest.product_binding.product_code == ""

    def test_invalid_mode_rejected(self, tmp_path):
        app_dir = _write_app(tmp_path, "app_bad", product_binding={"mode": "weird"})
        with pytest.raises(AppManifestError, match="mode"):
            load_manifest(app_dir)

    def test_absent_binding_is_none(self, tmp_path):
        app_dir = _write_app(tmp_path, "app_none")
        assert load_manifest(app_dir).product_binding is None


class TestTablePrefix:
    """表前缀声明与校验（roadmap §6.2.2 / G2，仅校验层，不改写物理表名）"""

    def test_default_prefix_is_app_id(self, tmp_path):
        app_dir = _write_app(tmp_path, "prefix_app")
        assert load_manifest(app_dir).table_prefix == "prefix_app"

    def test_explicit_prefix_parsed(self, tmp_path):
        app_dir = _write_app(tmp_path, "prefix_app2", table_prefix="wh_ops")
        assert load_manifest(app_dir).table_prefix == "wh_ops"

    @pytest.mark.parametrize("bad", ["Bad", "1abc", "abc_", "a__b", "a-b"])
    def test_invalid_prefix_rejected(self, tmp_path, bad):
        app_dir = _write_app(tmp_path, "prefix_bad", table_prefix=bad)
        with pytest.raises(AppManifestError, match="table_prefix"):
            load_manifest(app_dir)

    def test_too_long_prefix_rejected(self, tmp_path):
        app_dir = _write_app(tmp_path, "prefix_long", table_prefix="a" + "b" * 32)
        with pytest.raises(AppManifestError, match="table_prefix"):
            load_manifest(app_dir)

    def test_duplicate_prefix_across_apps_rejected(self, tmp_path):
        _write_app(tmp_path, "dup_a", table_prefix="dup")
        _write_app(tmp_path, "dup_b", table_prefix="dup")
        with pytest.raises(AppManifestError, match="重复声明"):
            discover_apps(tmp_path)


class TestExternalSystemsDecl:
    """`external_systems` 声明段（roadmap §6.2.5 (3)）：集成契约必填 + 枚举校验。"""

    _VALID = {
        "code": "erp_sap",
        "capability": "production_order",
        "transport": "file",
        "format": "idoc",
        "direction": "both",
        "master_data_owner": "external",
        "external_key_field": "order_no",
        "degradation": "continue",
    }

    def test_undeclared_is_empty(self, tmp_path):
        assert load_manifest(_write_app(tmp_path, "no_ext")).external_systems == []

    def test_real_app_unaffected(self):
        assert load_manifest(get_apps_root() / "hello_world").external_systems == []

    def test_valid_declaration_parsed(self, tmp_path):
        app_dir = _write_app(tmp_path, "with_ext", external_systems=[dict(self._VALID)])
        decl = load_manifest(app_dir).external_systems[0]
        assert decl.code == "erp_sap"
        assert decl.capability == "production_order"
        assert decl.transport == "file"
        assert decl.format == "idoc"
        assert decl.direction == "both"
        assert decl.master_data_owner == "external"
        assert decl.external_key_field == "order_no"
        assert decl.degradation == "continue"
        assert decl.reconciliation is None

    def test_capability_optional(self, tmp_path):
        item = {k: v for k, v in self._VALID.items() if k != "capability"}
        app_dir = _write_app(tmp_path, "ext_no_cap", external_systems=[item])
        assert load_manifest(app_dir).external_systems[0].capability == ""

    def test_inventory_truth_owner_inherits_master_data_owner(self, tmp_path):
        """缺省继承：解析期即物化，下游无需二次推导。"""
        decl = load_manifest(
            _write_app(tmp_path, "ext_owner_inherit",
                       external_systems=[dict(self._VALID)])
        ).external_systems[0]
        assert decl.inventory_truth_owner == decl.master_data_owner == "external"

    def test_inventory_truth_owner_explicit_override(self, tmp_path):
        item = dict(self._VALID, inventory_truth_owner="internal")
        decl = load_manifest(
            _write_app(tmp_path, "ext_owner_override", external_systems=[item])
        ).external_systems[0]
        assert decl.inventory_truth_owner == "internal"
        assert decl.master_data_owner == "external"

    @pytest.mark.parametrize("field,bad", [
        ("transport", "soap2"),
        ("format", "yaml"),
        ("direction", "sideways"),
        ("master_data_owner", "vendor"),
        ("inventory_truth_owner", "vendor"),
        ("degradation", "retry"),
    ])
    def test_invalid_enum_rejected(self, tmp_path, field, bad):
        item = dict(self._VALID, **{field: bad})
        app_dir = _write_app(tmp_path, "ext_bad_" + field, external_systems=[item])
        with pytest.raises(AppManifestError, match=field):
            load_manifest(app_dir)

    @pytest.mark.parametrize("missing", [
        "transport", "format", "direction", "master_data_owner",
        "external_key_field", "degradation",
    ])
    def test_missing_contract_field_rejected(self, tmp_path, missing):
        item = {k: v for k, v in self._VALID.items() if k != missing}
        app_dir = _write_app(tmp_path, "ext_miss_" + missing, external_systems=[item])
        with pytest.raises(AppManifestError, match=missing):
            load_manifest(app_dir)

    def test_enum_values_match_integration_connection(self):
        """单一事实：声明期枚举必须与运行期连接 schema 同值（改一边即失败）。"""
        from meta.core import app_loader

        schema_path = (get_apps_root().parent / "meta" / "schemas"
                       / "integration_connection.yaml")
        schema = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
        fields = {f["id"]: f for f in schema["fields"]}
        transports = [o["value"] for o in fields["channel_type"]["ui"]["options"]]
        directions = [o["value"] for o in fields["direction"]["ui"]["options"]]
        assert sorted(app_loader.EXTERNAL_SYSTEM_TRANSPORTS) == sorted(transports), \
            "transport 与 integration_connection.channel_type 取值已漂移"
        assert sorted(app_loader.EXTERNAL_SYSTEM_DIRECTIONS) == sorted(directions), \
            "direction 与 integration_connection.direction 取值已漂移"

    def test_duplicate_code_rejected(self, tmp_path):
        app_dir = _write_app(
            tmp_path, "ext_dup",
            external_systems=[dict(self._VALID), dict(self._VALID)])
        with pytest.raises(AppManifestError, match="重复"):
            load_manifest(app_dir)

    def test_non_list_rejected(self, tmp_path):
        app_dir = _write_app(tmp_path, "ext_shape", external_systems={"code": "erp"})
        with pytest.raises(AppManifestError, match="对象列表"):
            load_manifest(app_dir)


class TestReconciliationDecl:
    """`reconciliation` 与 `degradation: queue_with_reconciliation` 双向成对（§6.2.5）。"""

    _RECON = {"frequency": "hourly", "carrier": "report"}
    _VALID = dict(TestExternalSystemsDecl._VALID,
                  degradation="queue_with_reconciliation",
                  reconciliation=dict(_RECON))

    def test_paired_declaration_parsed(self, tmp_path):
        decl = load_manifest(
            _write_app(tmp_path, "ext_recon", external_systems=[dict(self._VALID)])
        ).external_systems[0]
        assert decl.degradation == "queue_with_reconciliation"
        assert decl.reconciliation.frequency == "hourly"
        assert decl.reconciliation.carrier == "report"

    def test_degradation_requires_reconciliation(self, tmp_path):
        item = {k: v for k, v in self._VALID.items() if k != "reconciliation"}
        with pytest.raises(AppManifestError, match="reconciliation"):
            load_manifest(_write_app(tmp_path, "ext_recon_miss",
                                     external_systems=[item]))

    @pytest.mark.parametrize("degradation", ["continue", "queue", "block"])
    def test_reconciliation_requires_matching_degradation(self, tmp_path, degradation):
        item = dict(self._VALID, degradation=degradation)
        with pytest.raises(AppManifestError, match="queue_with_reconciliation"):
            load_manifest(_write_app(tmp_path, "ext_recon_extra_" + degradation,
                                     external_systems=[item]))

    @pytest.mark.parametrize("missing", ["frequency", "carrier"])
    def test_missing_recon_field_rejected(self, tmp_path, missing):
        recon = {k: v for k, v in self._RECON.items() if k != missing}
        item = dict(self._VALID, reconciliation=recon)
        with pytest.raises(AppManifestError, match=missing):
            load_manifest(_write_app(tmp_path, "ext_recon_no_" + missing,
                                     external_systems=[item]))

    @pytest.mark.parametrize("field,bad", [
        ("frequency", "monthly"),
        ("carrier", "email"),
    ])
    def test_invalid_recon_enum_rejected(self, tmp_path, field, bad):
        item = dict(self._VALID, reconciliation=dict(self._RECON, **{field: bad}))
        with pytest.raises(AppManifestError, match=field):
            load_manifest(_write_app(tmp_path, "ext_recon_bad_" + field,
                                     external_systems=[item]))

    @pytest.mark.parametrize("inherited", ["direction", "source_of_truth"])
    def test_inherited_field_must_not_be_redeclared(self, tmp_path, inherited):
        """单一事实：direction / source_of_truth 分别继承，重复声明直接失败。"""
        item = dict(self._VALID,
                    reconciliation=dict(self._RECON, **{inherited: "external"}))
        with pytest.raises(AppManifestError, match=inherited):
            load_manifest(_write_app(tmp_path, "ext_recon_dup_" + inherited,
                                     external_systems=[item]))

    def test_non_object_rejected(self, tmp_path):
        item = dict(self._VALID, reconciliation="hourly")
        with pytest.raises(AppManifestError, match="对象"):
            load_manifest(_write_app(tmp_path, "ext_recon_shape",
                                     external_systems=[item]))
