extends Node2D
# Prints every input event, and captures the mouse after the first click, as a game does.

var turned := Vector2.ZERO

func say(text: String) -> void:
	print(text)

func _ready() -> void:
	say("ready %s | %s | audio %s" % [DisplayServer.get_name(), RenderingServer.get_video_adapter_name(), AudioServer.get_driver_name()])

func _input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		say("button %d %s at %s" % [event.button_index, "down" if event.pressed else "up", event.position])
		if event.pressed and event.button_index == 1:
			Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
	elif event is InputEventMouseMotion and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		turned += event.relative
		say("turned %s" % turned)
	elif event is InputEventKey and not event.echo:
		say("key %s %s" % [event.as_text_keycode(), "down" if event.pressed else "up"])

func _process(_delta: float) -> void:
	queue_redraw()

func _draw() -> void:
	draw_circle(Vector2(640, 360) + turned, 40, Color.ORANGE)
	if Input.is_key_pressed(KEY_W):
		draw_rect(Rect2(20, 20, 100, 100), Color.GREEN)
