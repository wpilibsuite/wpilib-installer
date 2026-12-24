using System.Text.Json.Nodes;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Wpilib.Installer;

internal sealed class ManagerUpdateWindow : Window
{
    readonly TextBlock message = new() { TextWrapping = TextWrapping.Wrap };
    readonly Button update = new() { Content = T("Update and restart"), IsEnabled = false };
    readonly Button close = new() { Content = T("Cancel"), IsCancel = true };
    readonly OperationControl control = new();
    bool working;

    public ManagerUpdateWindow(string root, string? report = null)
    {
        Title = T("Update WPILib Manager");
        Width = 720;
        Height = 460;
        MinWidth = 560;
        MinHeight = 400;
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        var content = new StackPanel
        {
            Spacing = 16,
            Children =
            {
                new TextBlock { Text = root, TextWrapping = TextWrapping.Wrap },
                message,
                new TextBlock
                {
                    Text = T(
                        "The manager will close and restart to install this update. Your installed workloads and projects will stay in place."
                    ),
                    TextWrapping = TextWrapping.Wrap,
                },
            },
        };
        UiAccessibility.Text(message, T("Manager update status"), announce: true);
        var footer = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            Spacing = 12,
            HorizontalAlignment = HorizontalAlignment.Right,
            Children = { close, update },
        };
        var grid = new Grid
        {
            Margin = new Thickness(24),
            RowDefinitions = new RowDefinitions("Auto,*,Auto"),
            RowSpacing = 16,
        };
        grid.Children.Add(
            new TextBlock
            {
                Text = Title,
                FontSize = 24,
                TextWrapping = TextWrapping.Wrap,
            }
        );
        var scroll = new ScrollViewer { Content = content };
        Grid.SetRow(scroll, 1);
        grid.Children.Add(scroll);
        Grid.SetRow(footer, 2);
        grid.Children.Add(footer);
        Content = grid;
        close.Click += (_, _) =>
        {
            control.Cancel();
            if (!working)
            {
                Close(false);
            }
        };
        Closing += (_, e) =>
        {
            if (working)
            {
                control.Cancel();
                e.Cancel = true;
            }
        };
        Closed += (_, _) => control.Dispose();
        Opened += async (_, _) =>
        {
            close.Focus();
            JsonObject plan;
            working = true;
            try
            {
                message.Text = T("Checking for an authenticated manager update…");
                plan = report is null
                    ? await Task.Run(() =>
                        Installation.Execute(
                            new Request
                            {
                                Command = "check-manager-update",
                                Root = root,
                                Online = true,
                            },
                            _ => { },
                            control
                        )
                    )
                    : new JsonObject
                    {
                        ["changed"] = true,
                        ["plan_id"] = new string('a', 64),
                        ["manager_release"] = new JsonObject { ["version"] = "2027.1-1.0-beta" },
                    };
                message.Text = plan["changed"]!.GetValue<bool>()
                    ? F(
                        "Manager version {0} is ready to download.",
                        Files.Text(plan["manager_release"]!["version"])
                    )
                    : T("The authenticated manager release is already installed.");
                update.IsEnabled = plan["changed"]!.GetValue<bool>();
            }
            catch (OperationCanceledException)
            {
                working = false;
                Close(false);
                return;
            }
            catch (Exception error)
            {
                message.Text = error.Message;
                return;
            }
            finally
            {
                working = false;
            }
            update.Click += async (_, _) =>
            {
                if (report is not null)
                {
                    return; // Screenshot mode never starts or applies an update.
                }
                working = true;
                update.IsEnabled = false;
                try
                {
                    message.Text = T("Downloading and verifying the manager update…");
                    await Task.Run(() =>
                        ManagerHandoff.PrepareAndLaunch(
                            root,
                            Files.Text(plan["plan_id"]),
                            _ => { },
                            control
                        )
                    );
                    working = false;
                    Close(true);
                }
                catch (OperationCanceledException)
                {
                    working = false;
                    Close(false);
                }
                catch (Exception error)
                {
                    message.Text =
                        error.Message
                        + " "
                        + T("Close this review and check again before retrying.");
                }
                finally
                {
                    working = false;
                }
            };
            if (report is not null)
            {
                await Task.Delay(200);
                void Capture(string suffix)
                {
                    using var bitmap = new RenderTargetBitmap(
                        new PixelSize((int)Bounds.Width, (int)Bounds.Height),
                        new Vector(96, 96)
                    );
                    bitmap.Render(this);
                    bitmap.Save(
                        Path.ChangeExtension(report, suffix),
                        PngBitmapEncoderOptions.Default
                    );
                }
                Capture("manager-update.png");
                Width = MinWidth;
                Height = MinHeight;
                await Task.Delay(150);
                UpdateLayout();
                Capture("manager-update-compact.png");
                var point = footer.TranslatePoint(default, this) ?? default;
                Storage.Write(
                    Path.ChangeExtension(report, "manager-update.json"),
                    Archive.Canonical(
                        new JsonObject
                        {
                            ["update_enabled"] = update.IsEnabled,
                            ["cancel_focused"] = close.IsFocused,
                            ["actions_visible"] =
                                point.Y >= 0 && point.Y + footer.Bounds.Height <= Bounds.Height,
                            ["applied"] = false,
                        }
                    )
                );
                Close(false);
            }
        };
    }
}

internal sealed class ManagerRestartWindow : Window
{
    public ManagerRestartWindow(ManagerRestartRequest request)
    {
        Title = T("Updating WPILib Manager");
        Width = 660;
        Height = 420;
        MinWidth = 520;
        MinHeight = 340;
        var message = new TextBlock
        {
            Text = T("Waiting for the previous manager to close…"),
            TextWrapping = TextWrapping.Wrap,
        };
        UiAccessibility.Text(message, T("Manager update status"), announce: true);
        var close = new Button
        {
            Content = T("Cancel"),
            IsCancel = true,
            HorizontalAlignment = HorizontalAlignment.Right,
        };
        var grid = new Grid
        {
            Margin = new Thickness(24),
            RowDefinitions = new RowDefinitions("*,Auto"),
            RowSpacing = 16,
        };
        grid.Children.Add(new ScrollViewer { Content = message });
        Grid.SetRow(close, 1);
        grid.Children.Add(close);
        Content = grid;
        bool working = true;
        var control = new OperationControl(() =>
            Dispatcher.UIThread.Post(() =>
            {
                close.IsEnabled = false;
                message.Text = T("Replacing the manager. Please wait for completion.");
            })
        );
        close.Click += (_, _) =>
        {
            if (working)
            {
                control.Cancel();
            }
            else
            {
                Close();
            }
        };
        Closing += (_, e) =>
        {
            if (working)
            {
                control.Cancel();
                e.Cancel = true;
            }
        };
        Closed += (_, _) => control.Dispose();
        Opened += async (_, _) =>
        {
            try
            {
                await ManagerHandoff.WaitForPrevious(request, control.Token);
                await Task.Run(() =>
                    Coordinator.Execute(
                        new Request
                        {
                            Command = "update-manager",
                            Root = request.Root,
                            ExpectedPlan = request.Plan,
                            ConfirmManagerUpdate = true,
                            Cached = true,
                        },
                        _ => { },
                        control
                    )
                );
                ManagerHandoff.RestartInstalled(request.Root, request.Report);
                working = false;
                Close();
            }
            catch (OperationCanceledException)
            {
                working = false;
                Close();
            }
            catch (Exception error)
            {
                message.Text =
                    error.Message
                    + "\n\n"
                    + T(
                        "Reopen the retained manager to inspect recovery before retrying an interrupted update."
                    );
                working = false;
                close.Content = T("Close");
                close.IsEnabled = true;
                if (request.Report is not null)
                {
                    Storage.Write(
                        request.Report,
                        Archive.Canonical(
                            new JsonObject { ["status"] = "error", ["message"] = error.Message }
                        )
                    );
                    Close();
                }
            }
        };
    }
}
