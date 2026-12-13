extends RefCounted
## One local-space decoration layer per runtime GLB, including scaled venues.
const Flocks := preload("res://biomes/flocks.gd")
const Embers := preload("res://biomes/embers.gd")
const Celestial := preload("res://biomes/celestial.gd")
const BUILDERS := {
    "tide": Flocks, "cloud": Flocks,
    "forest": Embers, "ember": Embers,
    "aurora": Celestial, "aether": Celestial,
}


class Layer extends Node3D:
    var biome: String
    var high_quality: bool


static func populate(model: Node3D, key: String, high: bool) -> void:
    if not is_instance_valid(model) or model.is_queued_for_deletion() or not BUILDERS.has(key):
        return
    var existing := model.get_node_or_null(^"StageHabitat")
    if existing:
        # Preserve any identically named node authored in the source asset.
        if not existing is Layer or (existing.biome == key and existing.high_quality == high):
            return
        existing.free()

    var layer := Layer.new()
    layer.name = "StageHabitat"
    layer.biome = key
    layer.high_quality = high
    model.add_child(layer)
    BUILDERS[key].build(layer, key, high)
