# SAGA 3D Phase 4 — headless scene smoke test (DEV-P4-4).
#
# Run with:
#   godot --headless --path godot --script tests/scene_smoke.gd
#   .venv\Scripts\python scripts\check_godot.py --smoke
#
# It instantiates main.tscn WITHOUT adding it to the SceneTree, so main.gd._ready() never runs
# and world_client never opens a socket. This keeps the check free of runtime/network side
# effects while still proving that the scene loads, the scripts parse, the expected nodes
# exist, and the exported client properties are the documented defaults.
#
# Exit 0 = pass, 1 = one or more checks failed (details are pushed as errors).
extends SceneTree

const SCENE_PATH := "res://scenes/main.tscn"

var _failures: Array[String] = []


func _init() -> void:
	_run()
	if _failures.is_empty():
		print("SCENE_SMOKE_PASS: %s" % SCENE_PATH)
		quit(0)
	else:
		for failure in _failures:
			push_error("SCENE_SMOKE_FAIL: %s" % failure)
		quit(1)


func _run() -> void:
	var packed: PackedScene = load(SCENE_PATH)
	if packed == null:
		_failures.append("cannot load %s" % SCENE_PATH)
		return
	var scene: Node = packed.instantiate()
	if scene == null:
		_failures.append("cannot instantiate %s" % SCENE_PATH)
		return

	_require_node(scene, "WorldClient")
	_require_node(scene, "HandMarker")
	_require_node(scene, "GrabbableCube")
	_require_node(scene, "StatusUI")

	var client: Node = scene.get_node_or_null("WorldClient")
	if client != null:
		_require_property(client, "host", "127.0.0.1")
		_require_property(client, "port", 8765)
		_require_property(client, "ws_path", "/ws/world")
		_require_method(client, "set_session")
		_require_method(client, "send_hello")
		_require_method(client, "send_ack")
		_require_method(client, "register_object")
		_require_signal(client, "world_ready")
		_require_signal(client, "connected_changed")
		_require_signal(client, "grab_request")

	var cube: Node = scene.get_node_or_null("GrabbableCube")
	if cube != null:
		_require_method(cube, "begin_grab")
		_require_method(cube, "move_to")
		_require_method(cube, "release_grab")
		_require_method(cube, "is_grabbable")

	var marker: Node = scene.get_node_or_null("HandMarker")
	if marker != null:
		_require_method(marker, "set_target")
		_require_method(marker, "mark_lost")

	var ui: Node = scene.get_node_or_null("StatusUI")
	if ui != null:
		_require_method(ui, "set_connection")
		_require_method(ui, "set_session_id")
		_require_method(ui, "set_host_state")

	scene.free()


func _require_node(root: Node, path: String) -> void:
	if root.get_node_or_null(path) == null:
		_failures.append("missing node %s" % path)


func _require_method(obj: Object, method: String) -> void:
	if not obj.has_method(method):
		_failures.append("%s missing method %s" % [_describe(obj), method])


func _require_signal(obj: Object, signal_name: String) -> void:
	if not obj.has_signal(signal_name):
		_failures.append("%s missing signal %s" % [_describe(obj), signal_name])


func _require_property(obj: Object, property_name: String, expected: Variant) -> void:
	if not _has_property(obj, property_name):
		_failures.append("%s missing property %s" % [_describe(obj), property_name])
		return
	var actual: Variant = obj.get(property_name)
	if typeof(actual) != typeof(expected):
		_failures.append("%s.%s type %s != expected %s" % [_describe(obj), property_name,
			type_string(typeof(actual)), type_string(typeof(expected))])
		return
	if actual != expected:
		_failures.append("%s.%s == %s (expected %s)" % [_describe(obj), property_name, actual, expected])


func _has_property(obj: Object, property_name: String) -> bool:
	for property in obj.get_property_list():
		if str(property.get("name", "")) == property_name:
			return true
	return false


func _describe(obj: Object) -> String:
	if obj is Node:
		return str((obj as Node).get_path())
	return str(obj)
