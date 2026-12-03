#include <gtk/gtk.h>
#include <glib-unix.h>
#include <webkit2/webkit2.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct {
    const char *name;
    GtkWidget *window;
    WebKitWebView *view;
    unsigned generation;
} Pane;

static Pane panel = { .name = "panel" };
static Pane main_pane = { .name = "main" };
static Pane remote = { .name = "remote" };
static gboolean share;

static void receive_message(WebKitUserContentManager *manager, WebKitJavascriptResult *result, Pane *pane)
{
    if (manager != webkit_web_view_get_user_content_manager(pane->view))
        g_error("message landed in a different content manager");
    char *message = jsc_value_to_string(webkit_javascript_result_get_js_value(result));
    char *prefix = g_strdup_printf("%s %u ", pane->name, pane->generation);
    if (!g_str_has_prefix(message, prefix))
        g_error("different document reached the %s content manager: %s", pane->name, message);
    g_print("ipc %s %u %s\n", pane->name, pane->generation, message);
    g_free(prefix);
    g_free(message);
}

static void terminated(WebKitWebView *view, WebKitWebProcessTerminationReason reason, Pane *pane)
{
    if (view != pane->view)
        g_error("termination landed in a different view");
    g_print("terminated %s %u %d\n", pane->name, pane->generation, (int)reason);
}

static void destroyed(gpointer data, GObject *where)
{
    Pane *pane = data;
    if ((gpointer)pane->view == where)
        pane->view = NULL;
    g_print("finalized %s\n", pane->name);
}

static void serve_page(WebKitURISchemeRequest *request, gpointer data)
{
    (void)data;
    const char html[] = "<!doctype html><title>WebKit fixture</title><label>Draft <input id=draft></label>";
    GInputStream *stream = g_memory_input_stream_new_from_data(g_strdup(html), sizeof(html) - 1, g_free);
    webkit_uri_scheme_request_finish(request, stream, sizeof(html) - 1, "text/html");
    g_object_unref(stream);
}

static void make_pane(Pane *pane)
{
    if (pane->window || pane->view)
        g_error("previous %s pane is still alive", pane->name);
    Pane *sibling = pane == &panel ? &main_pane : &panel;
    WebKitWebView *related = share && pane != &remote ? sibling->view : NULL;
    WebKitUserContentManager *manager = webkit_user_content_manager_new();
    WebKitSettings *settings = webkit_settings_new();
    webkit_settings_set_hardware_acceleration_policy(settings, WEBKIT_HARDWARE_ACCELERATION_POLICY_NEVER);
    ++pane->generation;
    char *source = g_strdup_printf(
        "window.fixtureReport = () => window.webkit.messageHandlers.external.postMessage("
        "'%s %u ' + document.getElementById('draft').value);"
        "document.addEventListener('DOMContentLoaded', () => {"
        "document.getElementById('draft').value = 'seed'; window.fixtureReport(); });",
        pane->name, pane->generation);
    WebKitUserScript *script = webkit_user_script_new(source,
        WEBKIT_USER_CONTENT_INJECT_TOP_FRAME, WEBKIT_USER_SCRIPT_INJECT_AT_DOCUMENT_START, NULL, NULL);
    webkit_user_content_manager_add_script(manager, script);
    webkit_user_script_unref(script);
    g_free(source);
    g_signal_connect(manager, "script-message-received::external", G_CALLBACK(receive_message), pane);
    if (!webkit_user_content_manager_register_script_message_handler(manager, "external"))
        g_error("could not register the window's message handler");

    pane->view = g_object_new(WEBKIT_TYPE_WEB_VIEW, "related-view", related,
        "user-content-manager", manager, "settings", settings, NULL);
    if (webkit_web_view_get_user_content_manager(pane->view) != manager
        || webkit_web_view_get_settings(pane->view) != settings)
        g_error("constructor ignored the new window's content manager or settings");
    if (related && (webkit_web_view_get_user_content_manager(related) == manager
        || webkit_web_view_get_settings(related) == settings
        || webkit_web_view_get_context(related) != webkit_web_view_get_context(pane->view)))
        g_error("related view has the wrong shared or independent properties");
    g_object_unref(manager);
    g_object_unref(settings);
    g_object_weak_ref(G_OBJECT(pane->view), destroyed, pane);
    g_signal_connect(pane->view, "web-process-terminated", G_CALLBACK(terminated), pane);
    pane->window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
    gtk_window_set_title(GTK_WINDOW(pane->window), pane->name);
    gtk_window_set_default_size(GTK_WINDOW(pane->window), 400, 300);
    gtk_container_add(GTK_CONTAINER(pane->window), GTK_WIDGET(pane->view));
    gtk_widget_show_all(pane->window);
    const char *url = pane == &remote ? "fixture-remote://remote.test/" : "wails://wails/";
    webkit_web_view_load_uri(pane->view, url);
    g_print("created %s %u %s\n", pane->name, pane->generation, related ? sibling->name : "none");
}

static void close_pane(Pane *pane)
{
    if (!pane->window)
        return;
    gtk_widget_destroy(pane->window);
    pane->window = NULL;
}

static void evaluate(Pane *pane, const char *js)
{
    if (!pane->view)
        g_error("no %s view to evaluate", pane->name);
    webkit_web_view_evaluate_javascript(pane->view, js, -1, NULL, NULL, NULL, NULL, NULL);
}

static gboolean command_ready(int fd, GIOCondition condition, gpointer data)
{
    (void)fd;
    (void)condition;
    GIOChannel *stdin_channel = data;
    char *line = NULL;
    GError *error = NULL;
    GIOStatus status = g_io_channel_read_line(stdin_channel, &line, NULL, NULL, &error);
    if (status == G_IO_STATUS_EOF) {
        gtk_main_quit();
        return G_SOURCE_REMOVE;
    }
    if (status != G_IO_STATUS_NORMAL)
        g_error("reading probe command: %s", error ? error->message : "unexpected status");
    g_strchomp(line);
    if (!strcmp(line, "quit")) {
        gtk_main_quit();
        g_free(line);
        return G_SOURCE_REMOVE;
    } else if (!strcmp(line, "make-remote")) {
        make_pane(&remote);
    } else if (!strcmp(line, "make-panel")) {
        make_pane(&panel);
    } else if (!strcmp(line, "make-main")) {
        make_pane(&main_pane);
    } else if (!strcmp(line, "close-panel")) {
        close_pane(&panel);
    } else if (!strcmp(line, "close-main")) {
        close_pane(&main_pane);
    } else if (!strcmp(line, "set-main-draft")) {
        evaluate(&main_pane, "document.getElementById('draft').value = 'main-kept'; window.fixtureReport();");
    } else if (!strcmp(line, "set-panel-draft")) {
        evaluate(&panel, "document.getElementById('draft').value = 'panel-kept'; window.fixtureReport();");
    } else if (!strcmp(line, "reopen-main")) {
        gtk_widget_hide(main_pane.window);
        gtk_widget_show_all(main_pane.window);
        evaluate(&main_pane, "window.fixtureReport();");
    } else if (!strcmp(line, "reopen-panel")) {
        gtk_widget_hide(panel.window);
        gtk_widget_show_all(panel.window);
        evaluate(&panel, "window.fixtureReport();");
    } else if (!strcmp(line, "terminate-panel")) {
        webkit_web_view_terminate_web_process(panel.view);
    } else {
        g_error("unknown probe command %s", line);
    }
    g_free(line);
    return G_SOURCE_CONTINUE;
}

int main(int argc, char **argv)
{
    if (argc != 3 || (strcmp(argv[1], "separate") && strcmp(argv[1], "related"))
        || (strcmp(argv[2], "panel") && strcmp(argv[2], "main"))) {
        fputs("usage: related_probe separate|related panel|main\n", stderr);
        return 2;
    }
    share = !strcmp(argv[1], "related");
    gboolean panel_first = !strcmp(argv[2], "panel");
    gtk_init(NULL, NULL);
    setvbuf(stdout, NULL, _IOLBF, 0);
    WebKitWebContext *context = webkit_web_context_get_default();
    webkit_web_context_register_uri_scheme(context, "wails", serve_page, NULL, NULL);
    webkit_web_context_register_uri_scheme(context, "fixture-remote", serve_page, NULL, NULL);
    g_print("webkit %u.%u.%u\n", webkit_get_major_version(), webkit_get_minor_version(), webkit_get_micro_version());
    make_pane(panel_first ? &panel : &main_pane);
    GIOChannel *stdin_channel = g_io_channel_unix_new(STDIN_FILENO);
    g_unix_fd_add(STDIN_FILENO, G_IO_IN | G_IO_HUP, command_ready, stdin_channel);
    gtk_main();
    g_io_channel_unref(stdin_channel);
    close_pane(&remote);
    close_pane(&panel);
    close_pane(&main_pane);
    return 0;
}
