using System.Diagnostics;
using System.Reflection;
using System.Text.Json.Nodes;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Platform.Storage;
using Avalonia.Styling;
using Avalonia.Themes.Fluent;
using Avalonia.Threading;
using Wpilib.Installer;

internal static class Program
{
    public static Request Request = new();
    public static ManagerRestartRequest? ManagerRestart;

    [STAThread]
    public static int Main(string[] args)
    {
        Installation.Resource = name =>
            Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
        try
        {
            if (args is ["--private-coordinator"])
            {
                return Coordinator.RunWorker().GetAwaiter().GetResult();
            }
            if (System.Runtime.CompilerServices.RuntimeFeature.IsDynamicCodeSupported)
            {
                // Managed UI iteration runs the current build in its persistent
                // development directory. Native delivery always uses the public app.
                Coordinator.LaunchApplication = () =>
                {
                    var start = new ProcessStartInfo(Environment.ProcessPath!);
                    if (Path.GetFileNameWithoutExtension(Environment.ProcessPath) == "dotnet")
                    {
                        start.ArgumentList.Add(
                            Path.Combine(AppContext.BaseDirectory, "wpilib-client.dll")
                        );
                    }
                    return start;
                };
            }
            // The native interoperability driver shares the installed verifier.
            if (args.Length > 0 && !args[0].StartsWith("--", StringComparison.Ordinal))
            {
                return Commands.Run(args).GetAwaiter().GetResult();
            }
            if (args.FirstOrDefault() == "--manager-update-handoff")
            {
                ManagerRestart = ManagerHandoff.Parse(args);
                Request = new Request
                {
                    Root = ManagerRestart.Root,
                    UiReport = ManagerRestart.Report,
                };
            }
            else
            {
                Request = Request.Parse(args);
            }
            NetworkTransport.Initialize(
                Request.NetworkSettingsPath,
                Request.ProxyUsername,
                Request.ProxyPasswordEnvironment
            );
            if (Request.Command is not null)
            {
                var value = Coordinator
                    .Execute(Request, Console.Error.WriteLine)
                    .GetAwaiter()
                    .GetResult();
                Console.WriteLine(value.ToJsonString());
                return 0;
            }
            Wpilib.Installer.Ui.UiText.Initialize(Request.UiLanguage, Request.UiReport is not null);
            LinuxTextRuntime.Initialize();
            var builder = AppBuilder.Configure<ManagerApp>().UsePlatformDetect();
            if (OperatingSystem.IsLinux())
            {
                string appId = LinuxDesktopIdentity.ForRoot(Request.Root);
                try
                {
                    LinuxDesktopIdentity.Prepare(
                        Request.Root,
                        Installation.PublicApplication,
                        Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                        Environment.GetEnvironmentVariable("XDG_DATA_HOME")
                    );
                }
                catch (Exception error)
                    when (error
                            is IOException
                                or UnauthorizedAccessException
                                or System.Text.Json.JsonException
                    )
                {
                    // Missing/read-only desktop metadata must not prevent installation.
                    Console.Error.WriteLine(
                        "Could not register the manager desktop icon: " + error.Message
                    );
                }
                builder = builder
                    .With(new X11PlatformOptions { WmClass = appId })
                    .With(new WaylandPlatformOptions { AppId = appId });
            }
            if (
                OperatingSystem.IsLinux()
                && !string.IsNullOrEmpty(Environment.GetEnvironmentVariable("WAYLAND_DISPLAY"))
            )
            {
                builder = builder.UseWayland();
            }
            return builder.StartWithClassicDesktopLifetime(args);
        }
        catch (Exception e)
        {
            // Preserve inner native/startup failures for diagnostics while stdout
            // retains the structured response used by the command-line client.
            Console.Error.WriteLine(e);
            Console.WriteLine(
                new JsonObject { ["status"] = "error", ["message"] = e.Message }.ToJsonString()
            );
            return 1;
        }
    }
}

internal sealed class ManagerApp : Application
{
    public override void Initialize()
    {
        Name = "WPILib Manager";
        Styles.Add(new FluentTheme());
        using var icon = Assembly
            .GetExecutingAssembly()
            .GetManifestResourceStream("wpilib-icon.png")!;
        Styles.Add(
            new Style(selector => selector.OfType<Window>())
            {
                Setters = { new Setter(Window.IconProperty, new WindowIcon(icon)) },
            }
        );
    }

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            UiContrast.Initialize(this, Program.Request.UiTestContrast);
            desktop.MainWindow = Program.ManagerRestart is { } restart
                ? new ManagerRestartWindow(restart)
                : new ManagerWindow(Program.Request);
        }
        base.OnFrameworkInitializationCompleted();
    }
}

internal sealed class ManagerWindow : Window
{
    readonly Request initial;
    readonly List<string> assets = [];
    readonly CheckBox downloadAssets = new()
    {
        Content = new TextBlock
        {
            Text = T("Download missing archives (including VS Code)"),
            TextWrapping = TextWrapping.Wrap,
        },
    };
    readonly TextBlock downloadAssetsHelp = new()
    {
        Text = T(
            "VS Code downloads directly from Microsoft. Existing files and verified cached downloads are used first. Turn this off to install without internet access."
        ),
        TextWrapping = TextWrapping.Wrap,
    };
    readonly TextBlock assetSummary = new() { TextWrapping = TextWrapping.Wrap };
    readonly TextBox upstreamDownloads = new()
    {
        IsReadOnly = true,
        AcceptsReturn = true,
        MaxHeight = 100,
        TextWrapping = TextWrapping.Wrap,
        IsVisible = false,
    };
    readonly Stopwatch clock = Stopwatch.StartNew();
    readonly TextBox folder = new(),
        media = new();
    readonly ComboBox source = new()
    {
        ItemsSource = new[]
        {
            T("Last installation source"),
            T("Offline bundle"),
            T("Online repositories"),
            T("Verified online cache"),
        },
        SelectedIndex = 0,
    };
    readonly ComboBox profile = new()
    {
        ItemsSource = new[] { T("Individual packages") },
        SelectedIndex = 0,
    };
    readonly StackPanel packageList = new() { Spacing = 4 };
    readonly TextBlock selectionSummary = new() { TextWrapping = TextWrapping.Wrap };
    readonly Dictionary<string, CheckBox> packageChoices = new(StringComparer.Ordinal);
    readonly Dictionary<string, CheckBox> workloadChoices = new(StringComparer.Ordinal);
    readonly StackPanel workloads = new() { Spacing = 8 };
    readonly TextBlock workloadHelp = new()
    {
        Text = T("Selections start from installed packages. A dash means partly selected."),
        TextWrapping = TextWrapping.Wrap,
    };
    readonly StackPanel wizardNavigation = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = 12,
    };
    readonly Button wizardBack = new() { Content = T("Back") };
    readonly Button wizardNext = new() { Content = T("Next") };
    readonly Button launchEditor = new()
    {
        Content = T("Open Visual Studio Code"),
        IsVisible = false,
        Margin = new Thickness(0, 0, 8, 0),
    };
    bool editorInstalled;
    bool sandboxApplicationInstalled;
    readonly Button sandboxSetup = new()
    {
        Content = T("Enable application sandbox…"),
        IsVisible = false,
    };
    readonly Button launchTools = new() { Content = T("Open a tool"), IsVisible = false };
    readonly Dictionary<string, MenuItem> toolLaunchItems = new(StringComparer.Ordinal);
    bool toolsInstalled;
    readonly Button helpAndSetup = new() { Content = T("Help and setup") };
    readonly MenuItem revealEditor = new()
    {
        Header = T("Show VS Code in Finder"),
        IsVisible = false,
    };
    readonly MenuItem sharedShortcuts = new()
    {
        Header = T("Create shared shortcuts (administrator)…"),
        IsVisible = false,
    };
    readonly TextBlock wizardHeading = new() { FontSize = 20, TextWrapping = TextWrapping.Wrap };
    readonly TextBlock wizardMessage = new() { TextWrapping = TextWrapping.Wrap };
    readonly Expander advancedSelection = new()
    {
        Header = T("Advanced selection"),
        IsExpanded = false,
    };
    readonly bool wizard;
    readonly bool workloadMode;
    int wizardStep;
    bool workloadDefaultsApplied;
    bool customizedWorkloads;
    bool unavailableWorkload;
    PackageSelection? selection;
    JsonObject? profiles;
    JsonObject? catalog;
    bool installedCatalog;
    bool renderingSelection;
    bool initialProfileApplied;
    readonly TextBlock status = new()
    {
        Text = T("Choose a source and check the available packages."),
        TextWrapping = TextWrapping.Wrap,
        TextTrimming = TextTrimming.CharacterEllipsis,
        MaxLines = 3,
    };
    readonly TextBox logs = new()
    {
        IsReadOnly = true,
        AcceptsReturn = true,
        Height = 120,
        TextWrapping = TextWrapping.Wrap,
    };
    readonly WrapPanel actions = new() { Orientation = Orientation.Horizontal };
    readonly Button cancelOperation = new() { Content = T("Cancel"), IsVisible = false };
    readonly Button retryOperation = new() { Content = T("Try again"), IsVisible = false };
    OperationRetry? retryIntent;
    int retryAttempts;
    OperationControl? operationControl;
    OperationProgress? renderedProgress;
    bool cancellationTestTriggered;
    readonly ProgressBar progress = new()
    {
        IsIndeterminate = true,
        IsVisible = false,
        Height = 4,
    };

    // Keep distinct controls so an indeterminate animation cannot linger when
    // a transfer switches to a known byte range (including a zero-percent start).
    readonly ProgressBar copyProgress = new()
    {
        IsIndeterminate = false,
        IsVisible = false,
        Minimum = 0,
        Maximum = 100,
        Height = 4,
    };
    readonly Expander details = new() { Header = T("Show details"), IsExpanded = false };
    readonly StackPanel inputs = new() { Spacing = 12 };
    readonly Expander sourceDetails = new()
    {
        Header = T("Source and installation folder"),
        IsExpanded = true,
    };
    readonly TextBlock sourceSummary = new()
    {
        TextWrapping = TextWrapping.Wrap,
        TextTrimming = TextTrimming.CharacterEllipsis,
        MaxLines = 2,
        IsVisible = false,
    };
    readonly HashSet<string> selected;
    JsonObject? result;
    string? error;
    bool busy;
    bool rendered;
    bool nativeActivated;

    public ManagerWindow(Request request)
    {
        initial = request;
        workloadMode = Installation.ReleaseYearFolder() is not null;
        wizard =
            workloadMode
            && request.MaintenanceAction is null
            && !File.Exists(Path.Combine(request.Root, ".wpilib-manager.json"));
        assets.AddRange(request.Assets);
        downloadAssets.IsChecked = request.DownloadAssets ?? true;
        ShowAssets();
        selected = new HashSet<string>(request.Packages);
        Title = T("WPILib Manager");
        Width = 940;
        Height = 780;
        MinWidth = 740;
        MinHeight = 640;
        folder.Text = request.Root;
        folder.IsReadOnly = Installation.ReleaseYearFolder() is not null;
        media.Text = request.Bundle ?? "";
        Avalonia.Automation.AutomationProperties.SetName(folder, T("Installation folder"));
        Avalonia.Automation.AutomationProperties.SetName(media, T("Offline bundle ZIP"));
        Avalonia.Automation.AutomationProperties.SetName(source, T("Package source"));
        Avalonia.Automation.AutomationProperties.SetName(profile, T("Installation use case"));
        Avalonia.Automation.AutomationProperties.SetName(logs, T("Operation log"));
        UiAccessibility.Text(status, T("Operation status"), announce: true);
        UiAccessibility.Text(selectionSummary, T("Package selection"), announce: true);
        UiAccessibility.Text(wizardHeading, T("Installation step"), announce: true);
        sandboxSetup.Click += async (_, _) => await Launch("linux-sandbox-setup");
        launchEditor.Click += async (_, _) => await Launch("launch-editor");
        var toolMenu = new MenuFlyout();
        foreach (
            var (id, name) in new[]
            {
                ("glass", T("Glass")),
                ("outlineviewer", T("OutlineViewer")),
                ("sysid", T("SysId")),
                ("datalogtool", T("Data Log Tool")),
                ("wpical", T("WPIcal")),
                ("elastic", T("Elastic")),
                ("advantagescope", T("AdvantageScope")),
                ("documentation", T("Offline WPILib documentation")),
            }
        )
        {
            var item = new MenuItem { Header = name, IsVisible = false };
            item.Click += async (_, _) => await Launch("launch-" + id);
            toolLaunchItems.Add(id, item);
            toolMenu.Items.Add(item);
        }
        launchTools.Flyout = toolMenu;
        var helpMenu = new MenuFlyout();
        foreach (
            var (name, url) in new[]
            {
                (T("WPILib documentation online"), "https://docs.wpilib.org/en/latest/"),
                (
                    T("Known issues"),
                    "https://docs.wpilib.org/en/latest/docs/yearly-overview/known-issues.html"
                ),
                (T("Release notes"), "https://github.com/wpilibsuite/allwpilib/releases/"),
                (
                    T("SystemCore beta information"),
                    "https://github.com/wpilibsuite/SystemcoreTesting"
                ),
            }
        )
        {
            var item = new MenuItem { Header = name };
            item.Click += async (_, _) =>
            {
                if (initial.UiReport is not null)
                    return;
                try
                {
                    if (!await Launcher.LaunchUriAsync(new Uri(url)))
                        status.Text = T("Could not open the web browser.");
                }
                catch (Exception e)
                {
                    status.Text = T("Could not open the web browser.");
                    logs.Text += e + Environment.NewLine;
                }
            };
            helpMenu.Items.Add(item);
        }
        revealEditor.Click += async (_, _) => await Launch("reveal-editor");
        sharedShortcuts.Click += async (_, _) => await Launch("authorize-shared-shortcuts");
        helpMenu.Items.Add(revealEditor);
        helpMenu.Items.Add(sharedShortcuts);
        helpAndSetup.Flyout = helpMenu;
        Avalonia.Automation.AutomationProperties.SetName(
            progress,
            T("Package operation in progress")
        );
        source.SelectedIndex =
            request.Cached ? 3
            : request.Online ? 2
            : request.Bundle is not null ? 1
            : wizard ? 2
            : 0;
        var browseFolder = new Button { Content = T("Browse folder…") };
        browseFolder.IsVisible = !folder.IsReadOnly;
        browseFolder.Click += async (_, _) =>
        {
            var paths = await StorageProvider.OpenFolderPickerAsync(
                new FolderPickerOpenOptions { AllowMultiple = false }
            );
            if (paths.Count > 0)
            {
                folder.Text = paths[0].TryGetLocalPath();
            }
        };
        var browseBundle = new Button { Content = T("Browse bundle…") };
        browseBundle.Click += async (_, _) =>
        {
            var paths = await StorageProvider.OpenFilePickerAsync(
                new FilePickerOpenOptions
                {
                    AllowMultiple = false,
                    FileTypeFilter =
                    [
                        new FilePickerFileType(T("Offline bundle")) { Patterns = ["*.zip"] },
                    ],
                }
            );
            if (paths.Count > 0)
            {
                media.Text = paths[0].TryGetLocalPath();
                source.SelectedIndex = 1;
            }
        };
        var browseAssets = new Button { Content = T("Choose downloaded archives…") };
        browseAssets.Click += async (_, _) =>
        {
            var paths = await StorageProvider.OpenFilePickerAsync(
                new FilePickerOpenOptions
                {
                    AllowMultiple = true,
                    FileTypeFilter =
                    [
                        new FilePickerFileType(T("Upstream archives"))
                        {
                            Patterns = ["*.zip", "*.tar.gz"],
                        },
                    ],
                }
            );
            foreach (var file in paths)
                if (file.TryGetLocalPath() is string path && !assets.Contains(path))
                    assets.Add(path);
            ShowAssets();
        };
        var clearAssets = new Button { Content = T("Clear archive selection") };
        clearAssets.Click += (_, _) =>
        {
            assets.Clear();
            ShowAssets();
        };
        UiAccessibility.Text(assetSummary, T("Selected upstream archives"));
        Avalonia.Automation.AutomationProperties.SetName(
            upstreamDownloads,
            T("Required upstream downloads")
        );
        foreach (
            var (label, command) in new[]
            {
                (T("Check packages / updates"), "verify"),
                (T("Install selected / profile"), "install"),
                (T("Update selected (empty = all)"), "update"),
                (T("Remove selected"), "remove"),
                (T("Uninstall all packages"), "uninstall"),
                (T("Clean download cache…"), "clean-cache"),
                (T("Installed packages"), "list"),
                (T("Recover interrupted operation…"), "recover"),
                (T("Update manager…"), "manager-update"),
            }
        )
        {
            var button = new Button { Content = label, Margin = new Thickness(0, 0, 8, 8) };
            button.Click += async (_, _) =>
            {
                await Launch(command);
            };
            actions.Children.Add(button);
        }
        var sourceInputs = new StackPanel { Spacing = 12 };
        sourceInputs.Children.Add(new TextBlock { Text = T("Installation folder") });
        sourceInputs.Children.Add(Row(folder, browseFolder));
        sourceInputs.Children.Add(new TextBlock { Text = T("Package source") });
        var networkSettings = new Button { Content = T("Network settings…") };
        networkSettings.Click += async (_, _) => await Launch("network-settings");
        sourceInputs.Children.Add(Row(source, networkSettings));
        sourceInputs.Children.Add(new TextBlock { Text = T("Offline bundle ZIP") });
        sourceInputs.Children.Add(Row(media, browseBundle));
        sourceInputs.Children.Add(downloadAssets);
        sourceInputs.Children.Add(downloadAssetsHelp);
        Avalonia.Automation.AutomationProperties.SetName(
            downloadAssets,
            T("Download missing archives (including VS Code)")
        );
        Avalonia.Automation.AutomationProperties.SetHelpText(
            downloadAssets,
            downloadAssetsHelp.Text
        );
        downloadAssets.IsCheckedChanged += (_, _) =>
        {
            ClearRetry();
            UpdateSourceSummary();
        };
        sourceInputs.Children.Add(
            new Expander
            {
                Header = T("Additional upstream downloads"),
                Content = new StackPanel
                {
                    Spacing = 8,
                    Children =
                    {
                        new TextBlock
                        {
                            Text = T(
                                "If you already have the required VS Code or other upstream archive, choose the intact file here."
                            ),
                            TextWrapping = TextWrapping.Wrap,
                        },
                        upstreamDownloads,
                        assetSummary,
                        browseAssets,
                        clearAssets,
                    },
                },
            }
        );
        sourceDetails.Content = sourceInputs;
        sourceDetails.PropertyChanged += (_, change) =>
        {
            if (change.Property == Expander.IsExpandedProperty)
            {
                sourceSummary.IsVisible = !sourceDetails.IsExpanded;
            }
        };
        UiAccessibility.Text(sourceSummary, T("Package source and installation folder"));
        inputs.Children.Add(sourceDetails);
        inputs.Children.Add(sourceSummary);
        UpdateSourceSummary();
        if (workloadMode)
        {
            foreach (
                var (id, label) in new[]
                {
                    ("java", T("Java")),
                    ("cpp", T("C++")),
                    ("python", T("Python (RobotPy)")),
                    ("tools", T("Tools")),
                }
            )
            {
                var box = new CheckBox
                {
                    Content = label,
                    IsVisible = id != "python" || Installation.RobotPyWorkload(),
                    IsChecked = wizard && (id != "python" || Installation.RobotPyWorkload()),
                    IsEnabled = wizard,
                };
                Avalonia.Automation.AutomationProperties.SetName(box, label);
                workloadChoices.Add(id, box);
                workloads.Children.Add(box);
                box.IsCheckedChanged += (_, _) =>
                {
                    if (renderingSelection)
                    {
                        return;
                    }
                    if (selection is null || profiles is null)
                    {
                        if (wizard)
                            ShowWizardStep(wizardStep);
                        return;
                    }
                    ClearRetry();
                    if (wizard && !customizedWorkloads)
                        selection.ChooseProfiles(
                            profiles,
                            workloadChoices.Where(p => p.Value.IsChecked == true).Select(p => p.Key)
                        );
                    else
                        selection = new PackageSelection(
                            catalog!,
                            WorkloadSelection.Toggle(
                                catalog!,
                                profiles,
                                selection.Roots,
                                id,
                                box.IsChecked == true
                            )
                        );
                    renderingSelection = true;
                    profile.SelectedIndex = 0;
                    renderingSelection = false;
                    RefreshSelection();
                };
            }
            if (wizard)
            {
                inputs.Children.Insert(0, wizardHeading);
                inputs.Children.Insert(1, wizardMessage);
                inputs.Children.Insert(2, workloads);
            }
            else
            {
                workloads.Orientation = Orientation.Horizontal;
                workloads.Spacing = 24;
                inputs.Children.Insert(
                    0,
                    new TextBlock { Text = T("Choose workloads"), FontSize = 20 }
                );
                inputs.Children.Insert(1, workloadHelp);
                inputs.Children.Insert(2, workloads);
            }
        }
        else
        {
            inputs.Children.Add(new TextBlock { Text = T("Use case") });
            inputs.Children.Add(profile);
        }
        inputs.Children.Add(selectionSummary);
        profile.SelectionChanged += (_, _) =>
        {
            if (
                renderingSelection
                || selection is null
                || profiles is null
                || profile.SelectedIndex <= 0
            )
            {
                return;
            }
            ClearRetry();
            if (
                profile.SelectedItem is not string name
                || profiles[name] is not JsonArray members
                || !members.All(id => catalog!.ContainsKey(Files.Text(id)))
            )
                return;
            selection.ChooseProfile(profiles, name);
            customizedWorkloads = true;
            RefreshSelection();
        };
        var packageScroll = new ScrollViewer { MaxHeight = 170, Content = packageList };
        var showPackages = new CheckBox
        {
            Content = T("Show individual packages"),
            IsChecked = true,
        };
        showPackages.IsCheckedChanged += (_, _) =>
            packageScroll.IsVisible = showPackages.IsChecked == true;
        if (workloadMode)
        {
            advancedSelection.Content = new StackPanel
            {
                Spacing = 8,
                Children =
                {
                    new TextBlock { Text = T("Catalog profiles") },
                    profile,
                    packageScroll,
                },
            };
            advancedSelection.PropertyChanged += (_, change) =>
            {
                if (change.Property == Expander.IsExpandedProperty && advancedSelection.IsExpanded)
                {
                    Dispatcher.UIThread.Post(
                        () => advancedSelection.BringIntoView(),
                        DispatcherPriority.Loaded
                    );
                }
            };
            inputs.Children.Add(advancedSelection);
        }
        if (wizard)
        {
            wizardNavigation.Children.Add(wizardBack);
            wizardNavigation.Children.Add(wizardNext);
            wizardBack.Click += (_, _) => ShowWizardStep(Math.Max(0, wizardStep - 1));
            wizardNext.Click += async (_, _) =>
            {
                if (wizardStep == 0)
                {
                    ShowWizardStep(1);
                }
                else if (wizardStep == 1)
                {
                    await Launch("verify");
                    if (error is null && catalog is not null)
                    {
                        ShowWizardStep(2);
                    }
                }
                else if (wizardStep == 2)
                {
                    await Launch("install");
                    if (error is null && result?["cancelled"]?.GetValue<bool>() != true)
                    {
                        ShowWizardStep(3);
                    }
                }
                else
                {
                    Close();
                }
            };
            ShowWizardStep(0);
        }
        else if (!workloadMode)
        {
            inputs.Children.Add(showPackages);
            inputs.Children.Add(packageScroll);
        }
        cancelOperation.Click += (_, _) => CancelOperation();
        retryOperation.Click += async (_, _) => await RetryOperation();
        ToolTip.SetTip(
            retryOperation,
            T("Checks the same source and selection again. Package changes require a new review.")
        );
        Avalonia.Automation.AutomationProperties.SetName(
            retryOperation,
            T("Retry the previous operation")
        );
        Avalonia.Automation.AutomationProperties.SetName(
            cancelOperation,
            T("Cancel current operation")
        );
        details.Content = logs;
        var header = new StackPanel
        {
            Spacing = 12,
            Margin = new Thickness(0, 0, 0, 20),
            Children =
            {
                new TextBlock
                {
                    Text = T("WPILib Manager"),
                    FontSize = 28,
                    FontWeight = FontWeight.SemiBold,
                },
                new TextBlock { Text = T("Package installation and maintenance"), FontSize = 16 },
            },
        };
        // Only the selection form scrolls. Status and actions must remain visible
        // on a small desktop or after a long package list has been loaded.
        var body = new ScrollViewer { Content = inputs, Margin = new Thickness(0, 0, 0, 12) };
        var footer = new Border
        {
            BorderThickness = new Thickness(0, 1, 0, 0),
            Padding = new Thickness(0, 12, 0, 0),
            Child = new StackPanel
            {
                Spacing = 8,
                Children =
                {
                    status,
                    progress,
                    copyProgress,
                    cancelOperation,
                    retryOperation,
                    new WrapPanel
                    {
                        Children = { launchEditor, launchTools, sandboxSetup, helpAndSetup },
                    },
                    wizard ? wizardNavigation : actions,
                    new Expander
                    {
                        Header = T("Maintenance options"),
                        IsVisible = wizard,
                        Content = wizard ? actions : null,
                    },
                    details,
                },
            },
        };
        footer.Bind(
            Border.BorderBrushProperty,
            new Avalonia.Markup.Xaml.MarkupExtensions.DynamicResourceExtension(
                "SystemControlForegroundBaseMediumBrush"
            )
        );
        var layout = new Grid
        {
            Margin = new Thickness(28),
            RowDefinitions = new RowDefinitions("Auto,*,Auto"),
        };
        Grid.SetRow(body, 1);
        Grid.SetRow(footer, 2);
        layout.Children.Add(header);
        layout.Children.Add(body);
        layout.Children.Add(footer);
        Content = layout;
        // A catalog belongs to an installation/source selection. Never keep its
        // package choices visible after the user changes that context.
        folder.TextChanged += (_, _) => InvalidateCatalog();
        media.TextChanged += (_, _) => InvalidateCatalog();
        source.SelectionChanged += (_, _) => InvalidateCatalog();
        Activated += (_, _) => nativeActivated = true;
        KeyDown += (_, args) =>
        {
            if (busy && args.Key == Key.Escape && args.KeyModifiers == KeyModifiers.None)
            {
                CancelOperation(); // The operation boundary still decides whether cancellation is safe.
                args.Handled = true;
            }
        };
        Closing += (_, e) =>
        {
            if (busy)
            {
                e.Cancel = true;
                if (operationControl?.Cancel() == true)
                {
                    cancelOperation.IsEnabled = false;
                    status.Text = T("Canceling… Waiting for verification and downloads to stop.");
                }
                else
                {
                    status.Text = T("Finishing package changes. Keep this window open.");
                }
            }
        };
        var progressTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(250) };
        progressTimer.Tick += (_, _) => ShowProgress();
        Opened += (_, _) => progressTimer.Start();
        Closed += (_, _) => progressTimer.Stop();
        Opened += (_, _) =>
            DispatcherTimer.RunOnce(
                async () =>
                {
                    rendered = true;
                    if (wizard)
                    {
                        workloadChoices["java"].Focus();
                    }
                    else
                    {
                        folder.Focus();
                    }
                    if (initial.UiReport is null)
                    {
                        if (initial.MaintenanceAction is not null)
                        {
                            await OpenMaintenanceEntry();
                        }
                        else if (
                            File.Exists(Path.Combine(folder.Text ?? "", ".wpilib-manager.json"))
                        )
                        {
                            await Launch("list");
                        }
                        return;
                    }
                    while (!NativeWindowReady() && clock.ElapsedMilliseconds < 10000)
                    {
                        await Task.Delay(25);
                    }
                    Capture("startup");
                    if (initial.MaintenanceAction is not null)
                        await OpenMaintenanceEntry();
                    if (initial.UiCommand is not null)
                    {
                        // Test sequences exercise changes within one window, where
                        // stale selection and inventory state would otherwise hide.
                        var commands = initial.UiCommand.Split(
                            ',',
                            StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries
                        );
                        for (int i = 0; i < commands.Length; i++)
                        {
                            if (commands[i] == "retry")
                            {
                                await RetryOperation();
                            }
                            else
                            {
                                await Launch(commands[i]);
                            }
                            if (
                                error is not null
                                && (i + 1 == commands.Length || commands[i + 1] != "retry")
                            )
                            {
                                break;
                            }
                        }
                    }
                    // Let layout and the compositor present controls populated by the
                    // asynchronous catalog result before recording native evidence.
                    await Task.Delay(150);
                    Capture("final");
                    // Exercise the same rendered content at the supported minimum
                    // size, including expanded diagnostics. This runs only in the
                    // native acceptance driver, never in an ordinary user session.
                    Width = MinWidth;
                    Height = MinHeight;
                    await Task.Delay(150);
                    Capture("compact");
                    details.IsExpanded = true;
                    await Task.Delay(150);
                    Capture("compact-details");
                    Close();
                },
                TimeSpan.FromMilliseconds(150)
            );
    }

    static Grid Row(Control field, Control button)
    {
        var grid = new Grid
        {
            ColumnDefinitions = new ColumnDefinitions("*,Auto"),
            ColumnSpacing = 12,
        };
        Grid.SetColumn(button, 1);
        grid.Children.Add(field);
        grid.Children.Add(button);
        return grid;
    }

    async Task OpenMaintenanceEntry()
    {
        // Load local inventory first, including when repositories are unreachable.
        // Uninstall then uses the ordinary review dialog and explicit Apply action.
        await Launch("list");
        if (
            error is null
            && initial.MaintenanceAction == "uninstall"
            && result?["packages"] is JsonObject packages
            && packages.Count > 0
        )
            await Launch("uninstall");
    }

    async Task Launch(string command, OperationRetry? retry = null)
    {
        if (busy)
        {
            return;
        }
        if (
            initial.UiReport is not null
            && command is "reveal-editor" or "authorize-shared-shortcuts"
        )
            return;
        if (command == "download-progress-check" && initial.UiReport is not null)
        {
            var previousStatus = status.Text;
            var normalWidth = Width;
            var normalHeight = Height;
            using var previewControl = new OperationControl();
            operationControl = previewControl;
            busy = true;
            cancelOperation.IsVisible = true;
            try
            {
                foreach (int percent in new[] { 0, 42, 100 })
                {
                    previewControl.Stage(OperationStage.PreparingPackages, 400 * 1024 * 1024);
                    previewControl.Advance(percent * 4 * 1024 * 1024);
                    ShowProgress();
                    await Task.Delay(150);
                    Capture($"download-progress-{percent}");
                    Width = MinWidth;
                    Height = MinHeight;
                    await Task.Delay(150);
                    Capture($"download-progress-{percent}-compact");
                    Width = normalWidth;
                    Height = normalHeight;
                    await Task.Delay(150);
                }
            }
            finally
            {
                busy = false;
                operationControl = null;
                renderedProgress = null;
                cancelOperation.IsVisible = false;
                progress.IsVisible = false;
                copyProgress.IsVisible = false;
                status.Text = previousStatus;
            }
            return;
        }
        if (command == "contrast-changes" && initial.UiReport is not null)
        {
            // An external test portal drives real OS preference notifications.
            // Observe and render them; do not select a palette from this hook.
            foreach (
                var (expected, phase) in new[]
                {
                    ("high-contrast-dark", "contrast-dark"),
                    ("high-contrast-light", "contrast-light"),
                    ("normal", "contrast-normal"),
                }
            )
            {
                var deadline = Stopwatch.StartNew();
                while (
                    UiContrast.Current != expected && deadline.Elapsed < TimeSpan.FromSeconds(40)
                )
                {
                    await Task.Delay(50);
                }
                if (UiContrast.Current != expected)
                {
                    error = "System contrast transition was not observed: " + expected;
                    return;
                }
                await Task.Delay(150);
                Capture(phase);
            }
            result = new JsonObject { ["status"] = "ok" };
            return;
        }
        if (command == "running-review-check" && initial.UiReport is not null)
        {
            var plan = new JsonObject
            {
                ["operation"] = "uninstall",
                ["installation"] = folder.Text,
                ["selected_payload_bytes"] = 0L,
                ["payload_sizes_complete"] = true,
                ["changes"] = new JsonArray(
                    new JsonObject
                    {
                        ["action"] = "remove",
                        ["name"] = "Glass",
                        ["installed"] = "2027.1.1.0",
                    }
                ),
                ["licenses"] = new JsonArray(),
                ["running_applications"] = new JsonArray(
                    new JsonObject
                    {
                        ["name"] = "Glass",
                        ["pid"] = 1234,
                        ["token"] = new string('a', 64),
                    },
                    new JsonObject
                    {
                        ["name"] = "Visual Studio Code",
                        ["pid"] = 5678,
                        ["token"] = new string('b', 64),
                    }
                ),
            };
            bool approved = await new OperationReviewWindow(
                plan,
                false,
                initial.UiReport
            ).ShowDialog<bool>(this);
            Archive.Require(!approved, "UI fixture authorized application shutdown");
            result = new JsonObject { ["status"] = "ok", ["cancelled"] = true };
            return;
        }
        if (command == "maintenance-workloads-check" && initial.UiReport is not null)
        {
            Archive.Require(
                workloadMode && !wizard && selection is not null && profiles is not null,
                "Maintenance workload check requires an installed release catalog"
            );
            var original = selection!.Roots.ToHashSet();
            Archive.Require(
                original.SetEquals(result!["inventory"]!.AsObject().Select(p => p.Key)),
                "Maintenance did not initialize from installed inventory"
            );
            Capture("maintenance-workloads-initial");
            await Launch("verify");
            Archive.Require(
                error is null && selection!.Roots.SetEquals(original),
                "Checking a source changed installed package choices"
            );
            var names = WorkloadSelection.Available(profiles!);
            var members = names
                .SelectMany(n => profiles![n]!.AsArray().Select(Files.Text))
                .ToHashSet();
            var extras = original.Except(members).ToHashSet();
            if (names.Contains("python"))
                extras.ExceptWith(["org.robotpy.python", "org.robotpy.sdk"]);
            for (int mask = 0; mask < (1 << names.Length); mask++)
            {
                for (int bit = 0; bit < names.Length; bit++)
                    workloadChoices[names[bit]].IsChecked = (mask & (1 << bit)) != 0;
                var expected = names
                    .Where((_, bit) => (mask & (1 << bit)) != 0)
                    .SelectMany(n => profiles![n]!.AsArray().Select(Files.Text))
                    .Concat(extras);
                Archive.Require(
                    selection!.Roots.SetEquals(expected),
                    "Maintenance workload combination lost shared/custom choices"
                );
            }
            // Show partial selection and the individual controls, then restore the
            // installed selection. These report-only checks never apply packages.
            packageChoices["org.wpilib.vscode.java"].IsChecked = false;
            Archive.Require(
                workloadChoices["java"].IsChecked is null
                    && workloadChoices["cpp"].IsChecked == true,
                "Advanced customization did not update workload states independently"
            );
            advancedSelection.IsExpanded = true;
            await Task.Delay(150);
            Capture("maintenance-workloads-advanced");
            var width = Width;
            var height = Height;
            Width = MinWidth;
            Height = MinHeight;
            await Task.Delay(150);
            Capture("maintenance-workloads-advanced-compact");
            advancedSelection.IsExpanded = false;
            Width = width;
            Height = height;
            selection = new PackageSelection(catalog!, original);
            RefreshSelection();
            result = new JsonObject
            {
                ["status"] = "ok",
                ["maintenance_combinations"] = 1 << names.Length,
                ["installed_selection_preserved"] = true,
            };
            return;
        }
        if (command == "wizard-check" && initial.UiReport is not null)
        {
            Archive.Require(
                wizard && selection is not null && profiles is not null,
                "Wizard check requires a release catalog"
            );
            var names = WorkloadSelection.Available(profiles!);
            ShowWizardStep(0);
            await Task.Delay(150);
            Capture("wizard-workloads");
            var workloadWidth = Width;
            var workloadHeight = Height;
            Width = MinWidth;
            Height = MinHeight;
            await Task.Delay(150);
            Capture("wizard-workloads-compact");
            Width = workloadWidth;
            Height = workloadHeight;
            for (int mask = 0; mask < (1 << names.Length); mask++)
            {
                for (int bit = 0; bit < names.Length; bit++)
                {
                    workloadChoices[names[bit]].IsChecked = (mask & (1 << bit)) != 0;
                }
                var expected = names
                    .Where((_, bit) => (mask & (1 << bit)) != 0)
                    .SelectMany(name => profiles![name]!.AsArray().Select(Files.Text));
                Archive.Require(
                    selection!.Roots.SetEquals(expected),
                    "Wizard workload combination differs from its catalog"
                );
                Archive.Require(
                    wizardNext.IsEnabled == (mask != 0),
                    "Empty wizard selection can advance"
                );
            }
            var edited = selection!.Roots.First(id => !selection.Required.Contains(id));
            packageChoices[edited].IsChecked = false;
            var customized = selection.Roots.ToHashSet(StringComparer.Ordinal);
            await Launch("verify");
            Archive.Require(
                error is null && selection!.Roots.SetEquals(customized),
                "Source refresh reset advanced choices"
            );
            ShowWizardStep(1);
            await Task.Delay(150);
            Capture("wizard-source");
            var sourceWidth = Width;
            var sourceHeight = Height;
            Width = MinWidth;
            Height = MinHeight;
            await Task.Delay(150);
            if (downloadAssets.IsVisible)
                downloadAssetsHelp.BringIntoView();
            await Task.Delay(150);
            Capture("wizard-source-compact");
            Width = sourceWidth;
            Height = sourceHeight;
            ShowWizardStep(2);
            await Task.Delay(150);
            Capture("wizard-ready");
            ShowWizardStep(0);
            Archive.Require(
                customizedWorkloads && selection.Roots.SetEquals(customized),
                "Wizard navigation reset advanced choices"
            );
            advancedSelection.IsExpanded = true;
            await Task.Delay(150);
            Capture("wizard-advanced");
            var normalWidth = Width;
            var normalHeight = Height;
            Width = MinWidth;
            Height = MinHeight;
            await Task.Delay(150);
            Capture("wizard-advanced-compact");
            bool priorEditor = editorInstalled;
            bool priorTools = toolsInstalled;
            var priorToolVisibility = toolLaunchItems.ToDictionary(
                p => p.Key,
                p => p.Value.IsVisible
            );
            editorInstalled = true;
            toolsInstalled = true;
            foreach (var item in toolLaunchItems.Values)
                item.IsVisible = true;
            ShowWizardStep(3);
            await Task.Delay(150);
            Capture("wizard-complete-compact");
            launchTools.Flyout!.ShowAt(launchTools);
            await Task.Delay(150);
            Capture("wizard-tools-compact");
            var toolPopup = TopLevel.GetTopLevel(toolLaunchItems.Values.First());
            Archive.Require(
                toolPopup is not null
                    && toolPopup != this
                    && toolLaunchItems.Values.All(item =>
                        item.IsEffectivelyVisible && item.Bounds.Height > 0
                    ),
                "Tool menu did not expose every installed application"
            );
            using (
                var bitmap = new RenderTargetBitmap(
                    new PixelSize((int)toolPopup!.Bounds.Width, (int)toolPopup.Bounds.Height),
                    new Vector(96, 96)
                )
            )
            {
                bitmap.Render(toolPopup);
                bitmap.Save(
                    Path.ChangeExtension(initial.UiReport!, "wizard-tools-menu.png"),
                    PngBitmapEncoderOptions.Default
                );
            }
            launchTools.Flyout.Hide();
            helpAndSetup.Flyout!.ShowAt(helpAndSetup);
            await Task.Delay(150);
            Capture("wizard-help-compact");
            var helpPopup = TopLevel.GetTopLevel(
                ((MenuFlyout)helpAndSetup.Flyout).Items.OfType<MenuItem>().First()
            );
            Archive.Require(helpPopup is not null && helpPopup != this, "Help menu did not open");
            using (
                var bitmap = new RenderTargetBitmap(
                    new PixelSize((int)helpPopup!.Bounds.Width, (int)helpPopup.Bounds.Height),
                    new Vector(96, 96)
                )
            )
            {
                bitmap.Render(helpPopup);
                bitmap.Save(
                    Path.ChangeExtension(initial.UiReport!, "wizard-help-menu.png"),
                    PngBitmapEncoderOptions.Default
                );
            }
            helpAndSetup.Flyout.Hide();
            Width = normalWidth;
            Height = normalHeight;
            await Task.Delay(150);
            Capture("wizard-complete");
            editorInstalled = priorEditor;
            toolsInstalled = priorTools;
            foreach (var (id, item) in toolLaunchItems)
                item.IsVisible = priorToolVisibility[id];
            ShowWizardStep(0);
            advancedSelection.IsExpanded = false;
            result = new JsonObject
            {
                ["status"] = "ok",
                ["wizard_combinations"] = 1 << names.Length,
                ["customization_preserved"] = true,
            };
            return;
        }
        if (
            command == "manager-update"
            || command == "manager-update-review-check" && initial.UiReport is not null
        )
        {
            bool handedOff = await new ManagerUpdateWindow(
                folder.Text ?? initial.Root,
                initial.UiReport
            ).ShowDialog<bool>(this);
            result = new JsonObject { ["status"] = "ok", ["handed_off"] = handedOff };
            if (handedOff)
            {
                Close();
            }
            return;
        }
        if (command == "network-settings")
        {
            var saved = await new NetworkSettingsWindow(initial.UiReport).ShowDialog<bool>(this);
            result = new JsonObject { ["status"] = "ok", ["changed"] = saved };
            if (saved)
            {
                InvalidateCatalog();
                status.Text = T("Network settings saved. Check the package source again.");
            }
            return;
        }
        var previousFocus = FocusManager?.GetFocusedElement();
        ClearRetry();
        busy = true;
        using var control = new OperationControl(() =>
            Dispatcher.UIThread.Post(() =>
            {
                cancelOperation.IsEnabled = false;
                details.Focus();
                status.Text =
                    command == "recover"
                        ? T("Saving reviewed recovery changes. Please wait for completion.")
                    : command == "clean-cache"
                        ? T("Removing reviewed cache files. Please wait for cleanup to finish.")
                    : T(
                        "Applying package changes. Cancellation is unavailable until this step finishes."
                    );
            })
        );
        operationControl = control;
        renderedProgress = null;
        copyProgress.IsVisible = false;
        copyProgress.Value = 0;
        cancelOperation.IsVisible = true;
        cancelOperation.IsEnabled = true;
        inputs.IsEnabled = false;
        actions.IsEnabled = false;
        launchEditor.IsEnabled = false;
        launchTools.IsEnabled = false;
        helpAndSetup.IsEnabled = false;
        sandboxSetup.IsEnabled = false;
        wizardNavigation.IsEnabled = false;
        cancelOperation.Focus();
        progress.IsVisible = true;
        error = null;
        result = null;
        logs.Text = "";
        status.Text = T("Working…");
        var req = retry?.CreateRequest()
            ?? new Request
            {
                Command = command,
                Root = folder.Text ?? "",
                Bundle = source.SelectedIndex == 1 ? media.Text ?? "" : null,
                Online = source.SelectedIndex == 2,
                Cached = source.SelectedIndex == 3,
                Packages = selection?.Roots.ToList() ?? selected.ToList(),
                Assets = assets.ToList(),
                DownloadAssets = source.SelectedIndex == 1 && downloadAssets.IsChecked == true,
                // Consent is specific to each review; an earlier GUI operation must not
                // pre-accept terms for another selection. Explicit CLI consent is preserved.
                AcceptLicenses = initial.AcceptLicenses,
                ConfirmCacheCleanup = initial.ConfirmCacheCleanup,
                ConfirmRecovery = initial.ConfirmRecovery,
                ExpectedPlan = command
                    is "install"
                        or "update"
                        or "remove"
                        or "uninstall"
                        or "clean-cache"
                        or "recover"
                    ? initial.ExpectedPlan
                    : null,
                Profile =
                    command == "install"
                        ? (initial.UiReport is not null ? initial.Profile : null)
                        : null,
            };
        if (
            command.StartsWith("launch-", StringComparison.Ordinal)
            || command is "reveal-editor" or "authorize-shared-shortcuts"
        )
            req = new Request { Command = command, Root = req.Root };
        try
        {
            // GUI and CLI share the operation layer. Run disk/network/Qt work off the UI
            // thread, and marshal progress messages back through the dispatcher.
            Task<JsonObject> Execute(Request operation) =>
                Task.Run(() =>
                    Coordinator.Execute(
                        operation,
                        line =>
                        {
                            // The acceptance hook routes Escape through the real UI at a named
                            // operation message, avoiding a race against tiny fixture files.
                            if (
                                !cancellationTestTriggered
                                && initial.UiCancelOn is string prefix
                                && line.StartsWith(prefix, StringComparison.Ordinal)
                            )
                            {
                                Dispatcher
                                    .UIThread.InvokeAsync(async () =>
                                    {
                                        if (cancellationTestTriggered)
                                        {
                                            return;
                                        }
                                        cancellationTestTriggered = true;
                                        ShowProgress();
                                        await Task.Delay(150);
                                        Capture("cancel-ready");
                                        var normalWidth = Width;
                                        var normalHeight = Height;
                                        Width = MinWidth;
                                        Height = MinHeight;
                                        await Task.Delay(150);
                                        UpdateLayout();
                                        Capture("cancel-ready-compact");
                                        Width = normalWidth;
                                        Height = normalHeight;
                                        await Task.Delay(150);
                                        UpdateLayout();
                                        cancelOperation.RaiseEvent(
                                            new KeyEventArgs
                                            {
                                                RoutedEvent = KeyDownEvent,
                                                Key = Key.Escape,
                                            }
                                        );
                                        Capture("cancel-requested");
                                    })
                                    .GetAwaiter()
                                    .GetResult();
                            }
                            Dispatcher.UIThread.Post(() =>
                            {
                                logs.Text = (logs.Text + line + Environment.NewLine);
                                if (logs.Text.Length > 30000)
                                {
                                    logs.Text = logs.Text[^25000..];
                                }
                            });
                        },
                        control
                    )
                );
            if (command == "linux-sandbox-setup")
            {
                status.Text = T("Reviewing application sandbox permissions…");
                result = await Execute(
                    new Request { Command = "linux-sandbox-setup", Root = req.Root }
                );
                if (
                    !await new LinuxSandboxReviewWindow(result, initial.UiReport).ShowDialog<bool>(
                        this
                    )
                )
                {
                    status.Text = T(
                        "Sandbox setup postponed. You can return to this step before opening the applications."
                    );
                    return;
                }
                cancelOperation.IsVisible = false;
                status.Text = T("Waiting for administrator authorization and sandbox setup…");
                result = await LinuxSandboxSetup.Authorize(result);
                status.Text =
                    result["applied"]?.GetValue<bool>() == true
                        ? T(
                            "Application sandbox permissions are active. Restart any open VS Code or AdvantageScope windows."
                        )
                        : T(
                            "Administrator authorization canceled. Sandbox permissions were not changed."
                        );
                return;
            }
            if (command == "recover")
            {
                status.Text = T("Inspecting the saved operation and installation files…");
                var plan = await Execute(
                    new Request { Command = "recovery-status", Root = req.Root }
                );
                result = plan;
                if (!plan["pending"]!.GetValue<bool>())
                {
                    status.Text = T("No interrupted operation was found for this installation.");
                    return;
                }
                logs.Text += Files.Text(plan["message"]) + Environment.NewLine;
                PlanPreview.RequireApproval(plan, req.ExpectedPlan);
                var review = new RecoveryReviewWindow(plan, req.ConfirmRecovery, initial.UiReport);
                if (!await review.ShowDialog<bool>(this))
                {
                    status.Text = T("Recovery review closed. No changes were made.");
                    return;
                }
                req.Bundle = null;
                req.Online = false;
                req.Cached = false;
                req.DownloadAssets = false;
                req.ExpectedPlan = Files.Text(plan["plan_id"]);
                req.ConfirmRecovery = true;
                req.CloseApplications = review.CloseApplications;
                result = await Execute(req);
                InvalidateCatalog();
                status.Text = result["recovery_archive"] is { } archive
                    ? F("Previous installation restored. Recovery copies: {0}", Files.Text(archive))
                    : T(
                        "Recovery completed. Open Installed packages or check a package source to continue."
                    );
                return;
            }
            if (command == "clean-cache")
            {
                // Cleanup is local and never needs a selected repository or bundle.
                req.Bundle = null;
                req.Online = false;
                req.Cached = false;
                req.DownloadAssets = false;
                status.Text = T("Finding downloaded cache files for review…");
                var plan = await Execute(
                    new Request
                    {
                        Command = "plan",
                        Operation = "clean-cache",
                        Root = req.Root,
                    }
                );
                PlanPreview.RequireApproval(plan, req.ExpectedPlan);
                if (plan["files"]!.AsArray().Count > 0)
                {
                    var review = new CacheCleanupReviewWindow(
                        plan,
                        req.ConfirmCacheCleanup,
                        initial.UiReport
                    );
                    if (!await review.ShowDialog<bool>(this))
                    {
                        result = new JsonObject
                        {
                            ["status"] = "ok",
                            ["changed"] = false,
                            ["cancelled"] = true,
                        };
                        status.Text = T("Cache cleanup canceled. No files were removed.");
                        return;
                    }
                }
                req.ExpectedPlan = Files.Text(plan["plan_id"]);
                req.ConfirmCacheCleanup = true;
                result = await Execute(req);
                status.Text = F(
                    "Removed {0} cached file(s), {1}. Installed packages and trust history are unchanged.",
                    result["removed_files"],
                    DiskSpace.Display(result["removed_bytes"]!.GetValue<long>())
                );
                return;
            }
            if (command is "install" or "update" or "remove" or "uninstall")
            {
                status.Text = T("Preparing package changes for review…");
                var plan = await Execute(
                    new Request
                    {
                        Command = "plan",
                        Operation = command,
                        Root = req.Root,
                        Bundle = req.Bundle,
                        Online = req.Online,
                        // Review replays the source already loaded by this UI,
                        // checking signatures, expiry and rollback floors locally.
                        // The actual request below remains online: Apply refreshes
                        // freshness and must still match the approved plan.
                        ReuseCatalogForPreview =
                            req.Online && catalog is not null && !installedCatalog,
                        Cached = req.Cached,
                        Packages = req.Packages,
                        Assets = req.Assets,
                        DownloadAssets = req.DownloadAssets,
                        Profile = req.Profile,
                    }
                );
                PlanPreview.RequireApproval(plan, req.ExpectedPlan);
                if (!plan["changed"]!.GetValue<bool>())
                {
                    // Re-run the bound no-op so its verified catalog/inventory
                    // refreshes the UI even if another manager changed it earlier.
                    req.ExpectedPlan = Files.Text(plan["plan_id"]);
                }
                else
                {
                    var review = new OperationReviewWindow(
                        plan,
                        req.AcceptLicenses,
                        initial.UiReport
                    );
                    if (!await review.ShowDialog<bool>(this))
                    {
                        result = new JsonObject
                        {
                            ["status"] = "ok",
                            ["changed"] = false,
                            ["cancelled"] = true,
                        };
                        status.Text = T("Changes canceled. No packages were changed.");
                        return;
                    }
                    req.AcceptLicenses =
                        command is "remove" or "uninstall" || review.AcceptLicenses;
                    req.CloseApplications = review.CloseApplications;
                    req.ExpectedPlan = Files.Text(plan["plan_id"]);
                    status.Text = T("Applying approved package changes…");
                }
            }
            result = await Execute(req);
            if (result["inventory"] is JsonObject installedResult)
            {
                editorInstalled = installedResult.ContainsKey("org.wpilib.vscode");
                revealEditor.IsVisible = OperatingSystem.IsMacOS() && editorInstalled;
                sharedShortcuts.IsVisible =
                    OperatingSystem.IsWindows() && installedResult.Count > 0 && workloadMode;
                sandboxApplicationInstalled =
                    editorInstalled || installedResult.ContainsKey("org.wpilib.advantagescope");
                sandboxSetup.IsVisible =
                    LinuxSandboxSetup.Recommended
                    && sandboxApplicationInstalled
                    && (!wizard || wizardStep == 3);
                launchEditor.IsVisible = editorInstalled && (!wizard || wizardStep == 3);
                foreach (var (id, item) in toolLaunchItems)
                    item.IsVisible = installedResult.ContainsKey(
                        "org.wpilib." + (id == "documentation" ? "docs.guide" : id)
                    );
                toolsInstalled = toolLaunchItems.Values.Any(item => item.IsVisible);
                launchTools.IsVisible = toolsInstalled && (!wizard || wizardStep == 3);
            }
            if (command.StartsWith("launch-", StringComparison.Ordinal))
            {
                status.Text =
                    command == "launch-editor"
                        ? T("Opened Visual Studio Code.")
                        : F("Opened {0}.", toolLaunchItems[command[7..]].Header);
                return;
            }
            status.Text =
                result["changed"]?.GetValue<bool>() == false
                    ? T("No package changes were needed.")
                    : T("Operation completed successfully.");
            if (result["packages"] is JsonObject packages)
            {
                bool firstCatalog = catalog is null;
                catalog = packages;
                installedCatalog = result["catalog_kind"]?.GetValue<string>() == "installed";
                UpdateSourceSummary();
                if (firstCatalog)
                {
                    sourceDetails.IsExpanded = false;
                }
                var downloads = result["external_downloads"]?.AsArray() ?? new JsonArray();
                upstreamDownloads.IsVisible = downloads.Count > 0;
                upstreamDownloads.Text = string.Join(
                    Environment.NewLine + Environment.NewLine,
                    downloads.Select(d =>
                        F(
                            "{0}: {1} ({2} bytes)\n{3}\nSHA-256: {4}",
                            Files.Text(d!["package"]),
                            Files.Text(d["download_name"]),
                            d["size"],
                            Files.Text(d["url"]),
                            Files.Text(d["sha256"])
                        )
                    )
                );
                var previousProfile =
                    profile.SelectedIndex > 0 ? profile.SelectedItem as string : null;
                IEnumerable<string> chosen = selection?.Roots ?? selected;
                if (
                    workloadMode
                    && !wizard
                    && !workloadDefaultsApplied
                    && initial.Profile is null
                    && initial.Packages.Count == 0
                )
                    chosen = result["inventory"]!.AsObject().Select(p => p.Key);
                selection = new PackageSelection(packages, chosen.Where(packages.ContainsKey));
                profiles = result["profiles"]!.AsObject();
                packageList.Children.Clear();
                packageChoices.Clear();
                foreach (var (id, p) in packages)
                {
                    var label = PackageLabel(id, p!, result["inventory"]!.AsObject());
                    var box = new CheckBox
                    {
                        Tag = label,
                        Content = new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap },
                    };
                    Avalonia.Automation.AutomationProperties.SetName(box, label);
                    box.IsCheckedChanged += (_, _) =>
                    {
                        if (renderingSelection)
                        {
                            return;
                        }
                        ClearRetry();
                        selection.Set(id, box.IsChecked == true);
                        customizedWorkloads = true;
                        // Customizing a profile preserves its other explicit choices.
                        renderingSelection = true;
                        profile.SelectedIndex = 0;
                        renderingSelection = false;
                        RefreshSelection();
                    };
                    packageChoices.Add(id, box);
                    packageList.Children.Add(box);
                }
                renderingSelection = true;
                var names = RefreshProfiles(packages, previousProfile);
                if (
                    !initialProfileApplied
                    && initial.Profile is not null
                    && profiles.ContainsKey(initial.Profile)
                    && profiles[initial.Profile]!
                        .AsArray()
                        .All(id => packages.ContainsKey(Files.Text(id)))
                )
                {
                    selection.ChooseProfile(profiles, initial.Profile);
                    profile.SelectedIndex = Array.IndexOf(names, initial.Profile);
                    initialProfileApplied = true;
                    customizedWorkloads = true;
                }
                if (wizard && !installedCatalog)
                {
                    unavailableWorkload = chosen.Any(id => !packages.ContainsKey(id));
                    foreach (var (id, box) in workloadChoices)
                    {
                        bool offered = profiles[id] is JsonArray { Count: > 0 };
                        if (
                            !box.IsVisible
                            && offered
                            && !customizedWorkloads
                            && !workloadDefaultsApplied
                        )
                            box.IsChecked = true;
                        if (!offered)
                        {
                            if (box.IsChecked == true)
                                unavailableWorkload = true;
                            box.IsChecked = false;
                        }
                        box.IsVisible = id != "python" || offered;
                        box.IsEnabled = offered;
                    }
                    if (
                        !customizedWorkloads
                        && initial.Profile is null
                        && initial.Packages.Count == 0
                    )
                    {
                        selection.ChooseProfiles(
                            profiles,
                            workloadChoices.Where(p => p.Value.IsChecked == true).Select(p => p.Key)
                        );
                    }
                    else
                    {
                        customizedWorkloads = true;
                    }
                    workloadDefaultsApplied = true;
                    advancedSelection.IsVisible = true;
                }
                if (workloadMode && !wizard)
                    workloadDefaultsApplied = true;
                renderingSelection = false;
                RefreshSelection();
                status.Text = installedCatalog
                    ? F(
                        "Showing {0} installed package(s) from local records. Select packages to remove, or check a source for installation and updates.",
                        packages.Count
                    )
                    : (
                        command is "verify" or "check-updates" ? T("Verified package catalog. ")
                        : result["changed"]?.GetValue<bool>() == false
                            ? T("No package changes were needed. ")
                        : T("Operation completed successfully. ")
                    ) + F("{0} update(s) available.", result["updates"]!.AsArray().Count);
            }
            else if (result["inventory"] is JsonObject inventory && catalog is not null)
            {
                // Removal uses local records. Keep the displayed source catalog
                // but refresh installed status without fetching repositories.
                if (installedCatalog)
                {
                    foreach (
                        string id in catalog
                            .Select(p => p.Key)
                            .Where(id => !inventory.ContainsKey(id))
                            .ToArray()
                    )
                    {
                        catalog.Remove(id);
                        packageList.Children.Remove(packageChoices[id]);
                        packageChoices.Remove(id);
                    }
                }
                if (command is "remove" or "uninstall")
                {
                    selection = new PackageSelection(
                        catalog,
                        inventory.Select(p => p.Key).Where(catalog.ContainsKey)
                    );
                    renderingSelection = true;
                    RefreshProfiles(catalog, null);
                    renderingSelection = false;
                }
                foreach (var (id, box) in packageChoices)
                {
                    box.Tag = PackageLabel(id, catalog[id]!, inventory);
                }
                RefreshSelection();
            }
            if (result["maven_metadata"]?["status"]?.GetValue<string>() == "error")
                status.Text = T(
                    "Packages are committed, but Maven metadata needs attention. Open details for repair instructions."
                );
        }
        catch (OperationCanceledException) when (control.CancellationRequested)
        {
            result = new JsonObject
            {
                ["status"] = "ok",
                ["changed"] = false,
                ["cancelled"] = true,
            };
            OfferRetry(req, control);
            status.Text = T(
                "Canceled. No packages were changed. Download progress is saved for retry."
            );
        }
        catch (Exception e)
        {
            InvalidateCatalog();
            // Keep requested roots as user intent, but discard the failed catalog.
            // The next attempt re-verifies metadata and resolves dependencies anew.
            selected.UnionWith(req.Packages);
            if (e is not RecoveryRequiredException && command != "recover")
                OfferRetry(req, control);
            Console.Error.WriteLine(e);
            error = e.Message;
            status.Text =
                command == "clean-cache"
                    ? T(
                        "Cache cleanup did not finish. Installed packages are unchanged. Open details, then retry to review the remaining cache files."
                    )
                    : T("Unable to complete: ")
                        + T(OperationFailure.Summary(e, control.HasStartedApplying));
            // Keep the full error available when the persistent status needs to
            // truncate a long path or diagnostic to fit a small window.
            logs.Text += e + Environment.NewLine;
        }
        finally
        {
            operationControl = null;
            cancelOperation.IsVisible = false;
            busy = false;
            inputs.IsEnabled = true;
            actions.IsEnabled = true;
            launchEditor.IsEnabled = true;
            launchTools.IsEnabled = true;
            helpAndSetup.IsEnabled = true;
            sandboxSetup.IsEnabled = true;
            wizardNavigation.IsEnabled = true;
            progress.IsVisible = false;
            copyProgress.IsVisible = false;
            if (
                previousFocus is not Control prior
                || TopLevel.GetTopLevel(prior) != this
                || !prior.IsEffectivelyVisible
                || !prior.IsEffectivelyEnabled
                || !prior.Focus()
            )
            {
                profile.Focus();
            }
        }
    }

    void ShowProgress()
    {
        var control = operationControl;
        if (!busy || control is null || control.CancellationRequested)
        {
            return;
        }
        var snapshot = control.Progress;
        if (snapshot == renderedProgress)
        {
            return;
        }
        renderedProgress = snapshot;
        status.Text = ProgressText.Describe(snapshot);
        progress.IsVisible = snapshot.TotalBytes is not > 0;
        copyProgress.IsVisible = !progress.IsVisible;
        copyProgress.Value = snapshot.TotalBytes is > 0
            ? 100.0 * snapshot.Bytes / snapshot.TotalBytes.Value
            : 0;
        Avalonia.Automation.AutomationProperties.SetName(progress, status.Text);
        Avalonia.Automation.AutomationProperties.SetName(copyProgress, status.Text);
    }

    void ClearRetry()
    {
        retryIntent = null;
        retryOperation.IsVisible = false;
    }

    void OfferRetry(Request request, OperationControl control)
    {
        if (control.HasStartedApplying && request.Command != "clean-cache")
        {
            return;
        }
        retryIntent = new OperationRetry(request);
        retryOperation.Content = request.Command switch
        {
            "install" => T("Retry installation"),
            "update" => T("Retry update"),
            "remove" => T("Retry removal"),
            "uninstall" => T("Retry uninstall"),
            "clean-cache" => T("Retry cache cleanup"),
            "list" => T("Reload installed packages"),
            _ => T("Retry package check"),
        };
        retryOperation.IsVisible = true;
    }

    async Task RetryOperation()
    {
        if (busy || retryIntent is not OperationRetry retry)
        {
            return;
        }
        retryAttempts++;
        if (initial.UiReport is not null)
        {
            await Task.Delay(150);
            Capture("retry-available");
        }
        await Launch(retry.Command, retry);
    }

    void CancelOperation()
    {
        if (operationControl?.Cancel() == true)
        {
            cancelOperation.IsEnabled = false;
            status.Text = T("Canceling… Waiting for verification and downloads to stop.");
        }
    }

    string PackageLabel(string id, JsonNode package, JsonObject inventory)
    {
        var name = package["name"]?.GetValue<string>() ?? id;
        var installed = inventory[id]?.GetValue<string>();
        if (installedCatalog)
        {
            return installed is null
                ? F("{0} — not installed", name)
                : F("{0} — installed {1}", name, installed);
        }
        var available = Files.Text(package["version"]);
        return installed is null
            ? F("{0} — available {1}; not installed", name, available)
            : F("{0} — available {1}; installed {2}", name, available, installed);
    }

    void ShowAssets()
    {
        ClearRetry();
        assetSummary.Text =
            assets.Count == 0
                ? T("No local archives selected. Verified cached archives can also be used.")
                : string.Join(Environment.NewLine, assets.Select(Path.GetFileName));
    }

    void UpdateSourceSummary()
    {
        downloadAssets.IsVisible = source.SelectedIndex == 1;
        downloadAssetsHelp.IsVisible = downloadAssets.IsVisible;
        var sourceName = installedCatalog
            ? T("Installed packages (local records)")
            : source.SelectedItem?.ToString() ?? T("Last installation source");
        var summary = F("{0} • {1}", sourceName, folder.Text);
        if (!installedCatalog && source.SelectedIndex == 1 && !string.IsNullOrEmpty(media.Text))
        {
            summary += Environment.NewLine + Path.GetFileName(media.Text);
        }
        if (!installedCatalog && downloadAssets.IsVisible && downloadAssets.IsChecked == true)
            summary += Environment.NewLine + T("Missing upstream archives will be downloaded.");
        sourceSummary.Text = summary;
        ToolTip.SetTip(sourceSummary, summary);
    }

    void InvalidateCatalog()
    {
        ClearRetry();
        installedCatalog = false;
        UpdateSourceSummary();
        if (catalog is null)
        {
            return;
        }
        catalog = null;
        sourceDetails.IsExpanded = true;
        upstreamDownloads.Text = "";
        upstreamDownloads.IsVisible = false;
        selected.Clear();
        if (wizard && customizedWorkloads && selection is not null)
            selected.UnionWith(selection.Roots);
        selection = null;
        profiles = null;
        workloadDefaultsApplied = false;
        if (!wizard)
            customizedWorkloads = false;
        if (workloadMode && !wizard)
        {
            renderingSelection = true;
            foreach (var box in workloadChoices.Values)
            {
                box.IsChecked = false;
                box.IsEnabled = false;
            }
            advancedSelection.IsEnabled = false;
            renderingSelection = false;
        }
        packageChoices.Clear();
        packageList.Children.Clear();
        profile.ItemsSource = new[] { T("Individual packages") };
        profile.SelectedIndex = 0;
        selectionSummary.Text = "";
        status.Text = T(
            "Source or installation folder changed. Check the available packages again."
        );
    }

    string[] RefreshProfiles(JsonObject packages, string? preferred)
    {
        var names = new[] { T("Individual packages") }
            .Concat(
                profiles!
                    .Where(p => p.Value!.AsArray().All(id => packages.ContainsKey(Files.Text(id))))
                    .Select(p => p.Key)
            )
            .ToArray();
        profile.ItemsSource = names;
        profile.SelectedIndex = Math.Max(0, Array.IndexOf(names, preferred));
        return names;
    }

    void RefreshSelection()
    {
        if (selection is null)
        {
            return;
        }
        var included = selection.Included;
        var required = selection.Required;
        renderingSelection = true;
        foreach (var (id, box) in packageChoices)
        {
            var label = required.Contains(id)
                ? F("{0} — required", (string)box.Tag!)
                : (string)box.Tag!;
            ((TextBlock)box.Content!).Text = label;
            Avalonia.Automation.AutomationProperties.SetName(box, label);
            box.IsChecked = included.Contains(id);
            box.IsEnabled = !required.Contains(id);
            ToolTip.SetTip(
                box,
                required.Contains(id)
                    ? T(
                        "Required for installation by your selected packages. Deselect the dependent package to omit this dependency."
                    )
                    : T(
                        "Explicit choice. Required dependencies are included automatically for installation and updates."
                    )
            );
            Avalonia.Automation.AutomationProperties.SetHelpText(
                box,
                required.Contains(id)
                    ? T("Automatically required dependency")
                    : T("Explicit package choice")
            );
        }
        if (wizard && customizedWorkloads && profiles is not null)
        {
            foreach (var (id, box) in workloadChoices)
                box.IsChecked = WorkloadSelection.State(profiles, id, included);
        }
        if (workloadMode && profiles is not null && (!wizard || installedCatalog))
        {
            workloadHelp.Text = WorkloadSelection.Names.Any(profiles.ContainsKey)
                ? T("Selections start from installed packages. A dash means partly selected.")
                : T(
                    "Check a package source to load workload choices. Your installed packages remain selected."
                );
            foreach (var (id, box) in workloadChoices)
            {
                box.IsChecked = WorkloadSelection.State(profiles, id, included);
                box.IsVisible =
                    id != "python" || profiles.ContainsKey(id) || box.IsChecked != false;
                box.IsEnabled =
                    profiles[id] is JsonArray members
                    && members.Any(p => catalog!.ContainsKey(Files.Text(p)));
                ToolTip.SetTip(
                    box,
                    box.IsEnabled
                        ? T(
                            "Select or clear this workload. Shared packages and other selections are preserved."
                        )
                        : T("Check a package source to select this workload.")
                );
            }
            advancedSelection.IsEnabled = true;
        }
        renderingSelection = false;
        selectionSummary.Text = F(
            "{0} selected; {1} required dependencies included for install/update. Removal affects explicit choices only.",
            selection.Roots.Count,
            required.Count
        );
        if (wizard)
        {
            selectionSummary.Text = F(
                "{0} packages selected, including {1} required dependencies.",
                included.Count,
                required.Count
            );
            if (customizedWorkloads)
            {
                selectionSummary.Text = T("Customized selection. ") + selectionSummary.Text;
            }
            if (unavailableWorkload)
                selectionSummary.Text =
                    T("Some choices are unavailable from this source. Review the selection. ")
                    + selectionSummary.Text;
            ShowWizardStep(wizardStep);
        }
    }

    void ShowWizardStep(int step)
    {
        bool changed = wizardStep != step;
        wizardStep = step;
        launchEditor.IsVisible = editorInstalled && step == 3;
        launchTools.IsVisible = toolsInstalled && step == 3;
        sandboxSetup.IsVisible =
            LinuxSandboxSetup.Recommended && sandboxApplicationInstalled && step == 3;
        wizardHeading.Text = step switch
        {
            0 => T("1. Choose workloads"),
            1 => T("2. Choose a package source"),
            2 => T("3. Review your installation"),
            _ => T("Installation complete"),
        };
        wizardMessage.Text = step switch
        {
            0 => T(
                "Choose one or more workloads. Check a source to enable Advanced selection for individual packages."
            ),
            1 => T(
                "Select online repositories or an offline bundle. With a bundle, the manager can download VS Code for you, or you can supply its archive below."
            ),
            2 => T(
                "Continue to review changes, storage and licenses. Use Back to change workloads or the source."
            ),
            _ when OperatingSystem.IsMacOS() && editorInstalled => T(
                "Your selected packages are installed. Use Help and setup → Show VS Code in Finder, then drag Visual Studio Code to your Dock for easy access."
            ),
            _ when sandboxSetup.IsVisible => T(
                "Your selected packages are installed. Enable application sandbox permissions before opening VS Code or AdvantageScope. This step asks for administrator authorization."
            ),
            _ => T(
                "Your selected packages are installed. You can use the retained manager for updates and maintenance."
            ),
        };
        workloads.IsVisible = step == 0;
        sourceDetails.IsVisible = step == 1;
        if (step == 1)
        {
            sourceDetails.IsExpanded = true;
        }
        sourceSummary.IsVisible = step == 2;
        selectionSummary.IsVisible = step is 0 or 2;
        advancedSelection.IsVisible = step == 0;
        advancedSelection.IsEnabled = catalog is not null;
        wizardBack.IsVisible = step is 1 or 2;
        wizardNext.Content = step switch
        {
            1 => T("Check source"),
            2 => T("Review installation…"),
            3 => T("Finish"),
            _ => T("Next"),
        };
        wizardNext.IsEnabled =
            step is 1 or 3
            || (
                selection is not null
                    ? selection.Roots.Count > 0
                    : workloadChoices.Values.Any(b => b.IsChecked == true)
            );
        if (changed)
        {
            Dispatcher.UIThread.Post(
                () =>
                {
                    if (wizardStep != step)
                    {
                        return;
                    }
                    Control focus = step switch
                    {
                        0 => workloadChoices.Values.FirstOrDefault(box =>
                            box.IsVisible && box.IsEnabled
                        ) ?? (Control)wizardNext,
                        1 => source,
                        _ => wizardNext,
                    };
                    focus.Focus();
                },
                DispatcherPriority.Loaded
            );
        }
    }

    int WaylandSurfaceCount()
    {
        if (PlatformImpl?.GetType().FullName != "Avalonia.Wayland.WindowImpl")
        {
            return 0;
        }
        // The pinned framework exposes this interface getter at runtime, but its
        // reference assembly hides the unstable API. Exact-type reflection keeps
        // the getter statically discoverable to NativeAOT; this is test evidence only.
        var property = typeof(Avalonia.Platform.ITopLevelImpl).GetProperty(
            "Surfaces",
            BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic
        );
        return property?.GetValue(PlatformImpl) is Array surfaces ? surfaces.Length : 0;
    }

    bool NativeWindowReady() =>
        rendered && IsVisible && (TryGetPlatformHandle() is not null || WaylandSurfaceCount() > 0);

    bool WithinClient(Control control)
    {
        var origin = control.TranslatePoint(new Point(0, 0), this);
        return control.IsVisible
            && origin is Point p
            && control.Bounds.Width > 0
            && control.Bounds.Height > 0
            && p.X >= 0
            && p.Y >= 0
            && p.X + control.Bounds.Width <= ClientSize.Width + 1
            && p.Y + control.Bounds.Height <= ClientSize.Height + 1;
    }

    void Capture(string phase)
    {
        var report = Path.GetFullPath(initial.UiReport!);
        Directory.CreateDirectory(Path.GetDirectoryName(report)!);
        var png = Path.ChangeExtension(report, phase + ".png");
        var size = new PixelSize((int)Bounds.Width, (int)Bounds.Height);
        using var bitmap = new RenderTargetBitmap(size, new Vector(96, 96));
        bitmap.Render(this);
        bitmap.Save(png, PngBitmapEncoderOptions.Default);
        var value = new JsonObject
        {
            ["native_window"] = NativeWindowReady(),
            ["backend"] = PlatformImpl?.GetType().FullName,
            ["native_activation_observed"] = nativeActivated,
            ["wayland_surface_count"] = WaylandSurfaceCount(),
            ["phase"] = phase,
            ["elapsed_ms"] = clock.ElapsedMilliseconds,
            ["size"] = new JsonArray(size.Width, size.Height),
            ["screenshot"] = png,
            ["result"] = result?.DeepClone(),
            ["error"] = error,
            ["status_text"] = status.Text,
            ["operation_stage"] = operationControl?.Progress.Stage.ToString(),
            ["progress_bytes"] = operationControl?.Progress.Bytes,
            ["progress_total_bytes"] = operationControl?.Progress.TotalBytes,
            ["progress_indeterminate"] = progress.IsVisible,
            ["progress_value"] = copyProgress.Value,
            ["ui_language"] = Wpilib.Installer.Ui.UiText.Language,
            ["ui_contrast"] = UiContrast.Current,
            ["ui_background"] = (Background as ISolidColorBrush)?.Color.ToString(),
            ["ui_foreground"] = (Foreground as ISolidColorBrush)?.Color.ToString(),
            ["accessible_status"] = UiAccessibility.Name(status),
            ["source_details_expanded"] = sourceDetails.IsExpanded,
            ["source_summary_visible"] = sourceSummary.IsVisible && WithinClient(sourceSummary),
            ["download_assets"] = downloadAssets.IsChecked == true,
            ["download_assets_visible"] = WithinClient(downloadAssets),
            ["profile_visible"] =
                (!workloadMode || advancedSelection.IsExpanded) && WithinClient(profile),
            ["workload_controls_visible"] =
                workloadMode && workloadChoices.Values.Where(b => b.IsVisible).All(WithinClient),
            ["wizard"] = wizard,
            ["wizard_step"] = wizardStep,
            ["wizard_heading_visible"] = wizard && WithinClient(wizardHeading),
            ["accessible_wizard_step"] = wizard ? UiAccessibility.Name(wizardHeading) : null,
            ["advanced_selection_expanded"] = workloadMode && advancedSelection.IsExpanded,
            ["workloads"] = new JsonObject(
                workloadChoices
                    .Where(p => p.Value.IsVisible)
                    .Select(p => new KeyValuePair<string, JsonNode?>(
                        p.Key,
                        JsonValue.Create(p.Value.IsChecked)
                    ))
            ),
            ["catalog_kind"] =
                catalog is null ? null
                : installedCatalog ? "installed"
                : "available",
            ["status_visible"] = WithinClient(status),
            ["retry_visible"] = retryOperation.IsVisible && WithinClient(retryOperation),
            ["retry_command"] = retryIntent?.Command,
            ["retry_attempts"] = retryAttempts,
            ["cancel_visible"] = cancelOperation.IsVisible && WithinClient(cancelOperation),
            ["cancel_enabled"] = cancelOperation.IsEnabled,
            ["cancellation_test_triggered"] = cancellationTestTriggered,
            ["actions_visible"] = WithinClient(wizard ? wizardNavigation : actions),
            ["details_expanded"] = details.IsExpanded,
            ["details_visible"] = details.IsExpanded && WithinClient(logs),
            ["package_labels"] = new JsonObject(
                packageChoices.Select(pair => new KeyValuePair<string, JsonNode?>(
                    pair.Key,
                    JsonValue.Create(((TextBlock)pair.Value.Content!).Text)
                ))
            ),
            ["selection"] = selection is null
                ? null
                : new JsonObject
                {
                    ["roots"] = new JsonArray(
                        selection
                            .Roots.Order()
                            .Select(x => (JsonNode?)JsonValue.Create(x))
                            .ToArray()
                    ),
                    ["required"] = new JsonArray(
                        selection
                            .Required.Order()
                            .Select(x => (JsonNode?)JsonValue.Create(x))
                            .ToArray()
                    ),
                    ["checked"] = new JsonArray(
                        packageChoices
                            .Where(x => x.Value.IsChecked == true)
                            .Select(x => (JsonNode?)JsonValue.Create(x.Key))
                            .OrderBy(x => Files.Text(x))
                            .ToArray()
                    ),
                    ["required_disabled"] = selection.Required.All(id =>
                        !packageChoices[id].IsEnabled
                    ),
                    ["profile"] = profile.SelectedItem as string,
                    ["available_profiles"] = new JsonArray(
                        profile
                            .Items.Cast<string>()
                            .Skip(1)
                            .Select(name => (JsonNode?)JsonValue.Create(name))
                            .ToArray()
                    ),
                },
        };
        if (phase is "compact-details" or "wizard-advanced-compact")
        {
            value["keyboard_accessibility"] = UiAccessibility.Audit(
                this,
                new Control[]
                {
                    folder,
                    media,
                    source,
                    downloadAssets,
                    profile,
                    logs,
                    cancelOperation,
                    retryOperation,
                    wizardBack,
                    wizardNext,
                }
                    .Concat(actions.Children.OfType<Control>())
                    .Concat(workloadChoices.Values)
                    .Concat(packageChoices.Values)
            );
        }
        Storage.Write(
            phase == "final" ? report : Path.ChangeExtension(report, phase + ".json"),
            Archive.Canonical(value)
        );
    }
}
