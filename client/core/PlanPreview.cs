using System.Text.Json.Nodes;

namespace Wpilib.Installer;

/// <summary>
/// A reviewable description of the exact verified operation. The fingerprint binds
/// approval to the installation, source, selection and complete package records,
/// so refreshing a catalog cannot silently change what an approved action does.
/// </summary>
public static class PlanPreview
{
    public static JsonObject Create(
        string root,
        string operation,
        JsonObject before,
        JsonObject after,
        IEnumerable<string> selected,
        JsonNode? registry
    )
    {
        var selection = selected.Order(StringComparer.Ordinal).ToArray();
        // Cache-vs-network status and root-fetch progress are diagnostics, not
        // changes to the authenticated catalog being approved.
        var registryBinding = new JsonObject();
        foreach (var name in new[] { "registry_id", "registry_revision", "registry_sha256" })
        {
            registryBinding[name] = registry?[name]?.DeepClone();
        }
        var binding = new JsonObject
        {
            ["schema"] = 1,
            ["installation"] = root,
            ["operation"] = operation,
            ["before"] = before.DeepClone(),
            ["after"] = after.DeepClone(),
            ["selected"] = new JsonArray(
                selection.Select(x => (JsonNode?)JsonValue.Create(x)).ToArray()
            ),
            ["registry"] = registryBinding,
        };
        var changes = new JsonArray();
        var affected = new List<string>();
        long selectedBytes = 0;
        bool completeSizes = true;
        foreach (var id in selection)
        {
            var prior = before[id];
            var next = after[id];
            var package = next ?? prior ?? throw new IOException("Plan omits selected package");
            string action =
                next is null ? "remove"
                : prior is null ? "install"
                : JsonNode.DeepEquals(prior["version"], next["version"]) ? "keep"
                : "update";
            changes.Add(
                (JsonNode)
                    new JsonObject
                    {
                        ["id"] = id,
                        ["name"] = package["name"]?.DeepClone() ?? JsonValue.Create(id),
                        ["action"] = action,
                        ["installed"] = prior?["version"]?.DeepClone(),
                        ["available"] = next?["version"]?.DeepClone(),
                    }
            );
            if (action == "keep")
                continue;
            affected.Add(id);
            if (package["file_records"] is JsonObject files)
            {
                foreach (var (_, file) in files)
                {
                    if (Files.Text(file!["type"]) == "file")
                    {
                        var size = file["size"]!.GetValue<long>();
                        Archive.Require(size >= 0, "Invalid planned file length");
                        selectedBytes = checked(selectedBytes + size);
                    }
                }
            }
            else
            {
                completeSizes = false;
            }
        }
        return new JsonObject
        {
            ["protocol_version"] = 1,
            ["status"] = "ok",
            ["installation"] = root,
            ["operation"] = operation,
            ["plan_id"] = Storage.Hash(Archive.Canonical(binding)),
            ["changes"] = changes,
            ["running_applications"] = RunningApplications.Describe(root, before, after, affected),
            ["licenses"] = operation is "remove" or "uninstall"
                ? new JsonArray()
                : LicenseMetadata.ForReview(after, affected),
            ["selected_payload_bytes"] = selectedBytes,
            ["payload_sizes_complete"] = completeSizes,
            ["packages"] = after.DeepClone(),
            ["registry"] = registry?.DeepClone(),
            ["changed"] = changes.Any(c => Files.Text(c!["action"]) != "keep"),
        };
    }

    public static void RequireApproval(JsonObject plan, string? expected)
    {
        if (expected is not null)
        {
            Archive.Require(
                expected == Files.Text(plan["plan_id"]),
                "The installation or package selection changed. Review a new plan before applying changes."
            );
        }
    }
}
