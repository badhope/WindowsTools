"""组件清单静态校验：所有被 manifest 声明的组件 YAML 必须带 spec 与可解析的 execution。

LangBot 4.12 的组件发现会静默跳过缺少 spec 或 execution 的组件（事件监听器 / 命令不会报错，
只是不加载），这里把这类部署事故挡在单测阶段。
"""
from __future__ import annotations

import ast
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _component_files():
    manifest = yaml.safe_load((PLUGIN_ROOT / "manifest.yaml").read_text(encoding="utf-8"))
    groups = manifest["spec"]["components"]
    files = []
    for kind, group in groups.items():
        for entry in group["fromDirs"]:
            base = PLUGIN_ROOT / entry["path"]
            assert base.is_dir(), f"fromDirs 路径不存在：{entry['path']}"
            found = sorted(base.glob("*.yaml")) + sorted(base.glob("*.yml"))
            assert found, f"{kind} 的 fromDirs 目录里没有任何组件 yaml：{entry['path']}"
            files.extend((kind, f) for f in found)
    return files


def test_every_component_yaml_is_discoverable():
    for declared_kind, path in _component_files():
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(doc, dict), path
        for key in ("apiVersion", "kind", "metadata", "spec", "execution"):
            assert key in doc, f"{path.name} 缺少 {key}（LangBot 会静默跳过该组件）"
        assert isinstance(doc["spec"], dict), f"{path.name} 的 spec 必须是对象（空写 spec: {{}}）"
        assert doc["kind"] == declared_kind, f"{path.name} kind 与 manifest 分组不一致"
        assert doc["metadata"].get("name"), f"{path.name} 缺少 metadata.name"
        assert doc["apiVersion"] == "v1", path.name


def test_every_component_execution_points_to_real_code():
    for _, path in _component_files():
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        py = doc["execution"]["python"]
        target = path.parent / py["path"]
        assert target.is_file(), f"{path.name} 的 execution.python.path 不存在：{py['path']}"
        tree = ast.parse(target.read_text(encoding="utf-8"))
        names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}
        assert py["attr"] in names, f"{path.name} 的 execution.python.attr 未在 {py['path']} 中定义：{py['attr']}"
