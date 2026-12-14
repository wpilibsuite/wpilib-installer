using System.Text.Json.Nodes;

namespace Wpilib.Installer;

internal sealed record PackagePlan(
    JsonObject After,
    HashSet<string> Selection,
    HashSet<string> Changes
)
{
    internal static PackagePlan Create(
        Request request,
        string command,
        Bundle bundle,
        JsonObject before,
        SortedDictionary<string, string> installed
    )
    {
        var selected = new HashSet<string>(request.Packages, StringComparer.Ordinal);
        if (request.Profile is not null)
        {
            Archive.Require(command == "install", "Profiles are only valid for install");
            var profile = bundle.Registry["profiles"]![request.Profile]?.AsArray()
                ?? throw new IOException("Unknown profile");
            selected.UnionWith(profile.Select(Files.Text));
        }
        if (command == "update")
        {
            if (selected.Count == 0)
            {
                selected.UnionWith(installed.Keys);
            }
            Archive.Require(
                selected.All(installed.ContainsKey),
                "Update requires installed components"
            );
            selected.IntersectWith(
                installed.Keys.Where(id =>
                    bundle.Packages[id] is JsonNode offered
                    && Files.Version(Files.Text(offered["version"])) > Files.Version(installed[id])
                )
            );
        }
        Archive.Require(
            command == "update" || selected.Count > 0,
            "Select at least one package or profile"
        );
        selected = bundle.Closure(selected);
        // An independent publisher may leave the registry. Retain its installed
        // records and include them in dependency and file ownership validation.
        var planned = before.DeepClone().AsObject();
        foreach (var id in selected)
        {
            var offered = bundle.Packages[id]!;
            if (before[id] is JsonNode prior)
                Archive.Require(
                    Files.Version(Files.Text(offered["version"]))
                        >= Files.Version(Files.Text(prior["version"])),
                    "Older media cannot downgrade an installed package"
                );
            if (
                planned[id] is JsonNode old
                && JsonNode.DeepEquals(old["version"], offered["version"])
            )
            {
                Archive.Require(
                    JsonNode.DeepEquals(old, offered),
                    "Publisher changed a package without increasing its version"
                );
            }
            planned[id] = offered.DeepClone();
        }
        // Validate the complete resulting package set, including unselected packages.
        // Download and verify every needed archive before invoking the mutating worker.
        Bundle.ValidatePlan(planned);

        var changes = selected
            .Where(id => !JsonNode.DeepEquals(before[id], planned[id]))
            .ToHashSet(StringComparer.Ordinal);
        return new(planned, selected, changes);
    }

    internal JsonObject Review(string root, string command, JsonObject before, Bundle bundle) =>
        PlanPreview.Create(root, command, before, After, Selection, bundle.Identity);

    internal JsonObject Unchanged(
        string root,
        string command,
        JsonObject before,
        Bundle bundle,
        Request request,
        JsonObject catalog
    )
    {
        var plan = Review(root, command, before, bundle);
        if (request.Command == "plan")
        {
            plan["storage"] = DiskSpace.Assess([]);
            plan["archive_prerequisites"] = new JsonArray();
            return plan;
        }
        PlanPreview.RequireApproval(plan, request.ExpectedPlan);
        catalog["message"] = "No package changes were needed.";
        catalog["changed"] = false;
        return catalog;
    }
}
