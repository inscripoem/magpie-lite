#define _XOPEN_SOURCE 700
#include <ctype.h>
#include <curl/curl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Public Tcl/Tk 8.6 and json-c entry points used by this local probe.
 * The runner has the shared libraries but not their development headers. */
typedef struct Tcl_Interp Tcl_Interp;
typedef struct Tcl_Obj Tcl_Obj;
typedef struct json_object Json;
typedef int (*TclProc)(void *, Tcl_Interp *, int, Tcl_Obj *const *);
extern void *Tcl_CreateObjCommand(Tcl_Interp *, const char *, TclProc, void *, void (*)(void *));
extern void Tcl_CallWhenDeleted(Tcl_Interp *, void (*)(void *, Tcl_Interp *), void *);
extern Tcl_Obj *Tcl_NewStringObj(const char *, int);
extern Tcl_Obj *Tcl_NewIntObj(int);
extern Tcl_Obj *Tcl_NewListObj(int, Tcl_Obj *const *);
extern int Tcl_ListObjAppendElement(Tcl_Interp *, Tcl_Obj *, Tcl_Obj *);
extern int Tcl_ListObjGetElements(Tcl_Interp *, Tcl_Obj *, int *, Tcl_Obj ***);
extern Tcl_Obj *Tcl_NewDictObj(void);
extern int Tcl_DictObjPut(Tcl_Interp *, Tcl_Obj *, Tcl_Obj *, Tcl_Obj *);
extern char *Tcl_GetString(Tcl_Obj *);
extern int Tcl_GetIntFromObj(Tcl_Interp *, Tcl_Obj *, int *);
extern int Tcl_GetWideIntFromObj(Tcl_Interp *, Tcl_Obj *, long long *);
extern void Tcl_SetObjResult(Tcl_Interp *, Tcl_Obj *);
extern const char *Tcl_GetVar(Tcl_Interp *, const char *, int);
extern const char *Tcl_SetVar(Tcl_Interp *, const char *, const char *, int);

extern Json *json_tokener_parse(const char *);
extern int json_object_object_get_ex(const Json *, const char *, Json **);
extern int json_object_object_add(Json *, const char *, Json *);
extern int json_object_put(Json *);
extern const char *json_object_get_string(Json *);
extern int json_object_get_boolean(const Json *);
extern size_t json_object_array_length(const Json *);
extern Json *json_object_array_get_idx(const Json *, size_t);
extern Json *json_object_new_object(void);
extern Json *json_object_new_array(void);
extern int json_object_array_add(Json *, Json *);
extern Json *json_object_new_string(const char *);
extern Json *json_object_new_boolean(int);
extern Json *json_object_new_int64(int64_t);
extern int json_object_is_type(const Json *, int);
extern const char *json_object_to_json_string_ext(Json *, int);

enum { OK = 0, ERROR = 1, GLOBAL_ONLY = 1, JSON_ARRAY = 5 };

struct Client {
    CURL *curl;
    struct curl_slist *headers;
    FILE *trace;
    char origin[32];
};

struct Body {
    char *data;
    size_t length;
};

static Json *member(Json *obj, const char *name) {
    Json *value = NULL;
    return obj && json_object_object_get_ex(obj, name, &value) ? value : NULL;
}

static const char *text(Json *obj, const char *name) {
    Json *value = member(obj, name);
    const char *string = value ? json_object_get_string(value) : NULL;
    return string ? string : "";
}

static size_t length(Json *array) {
    return array && json_object_is_type(array, JSON_ARRAY) ? json_object_array_length(array) : 0;
}

static int error(Tcl_Interp *interp, const char *message) {
    Tcl_SetObjResult(interp, Tcl_NewStringObj(message, -1));
    return ERROR;
}

static size_t receive(char *data, size_t size, size_t count, void *opaque) {
    struct Body *body = opaque;
    if (size && count > (SIZE_MAX - body->length - 1) / size)
        return 0;
    size_t n = size * count;
    char *next = realloc(body->data, body->length + n + 1);
    if (!next)
        return 0;
    body->data = next;
    memcpy(next + body->length, data, n);
    body->length += n;
    next[body->length] = '\0';
    return n;
}

static int request(struct Client *client, const char *route, const char *post,
                   struct Body *body, int allow_redirect) {
    char url[128];
    int n = snprintf(url, sizeof url, "%s%s", client->origin, route);
    if (n < 0 || (size_t)n >= sizeof url)
        return 0;
    curl_easy_setopt(client->curl, CURLOPT_URL, url);
    curl_easy_setopt(client->curl, CURLOPT_WRITEDATA, body);
    if (post)
        curl_easy_setopt(client->curl, CURLOPT_POSTFIELDS, post);
    else
        curl_easy_setopt(client->curl, CURLOPT_HTTPGET, 1L);
    if (curl_easy_perform(client->curl) != CURLE_OK)
        return 0;
    long code = 0;
    curl_easy_getinfo(client->curl, CURLINFO_RESPONSE_CODE, &code);
    return code >= 200 && code < (allow_redirect ? 400 : 300);
}

static Json *json_request(struct Client *client, const char *route, const char *post) {
    struct Body body = {0};
    int ok = request(client, route, post, &body, 0);
    Json *result = ok && body.data ? json_tokener_parse(body.data) : NULL;
    free(body.data);
    if (result && *text(result, "error")) {
        json_object_put(result);
        return NULL;
    }
    return result;
}

static void put(Tcl_Interp *interp, Tcl_Obj *row, const char *key, Tcl_Obj *value) {
    Tcl_DictObjPut(interp, row, Tcl_NewStringObj(key, -1), value);
}

static void put_string(Tcl_Interp *interp, Tcl_Obj *row, const char *key, const char *value) {
    put(interp, row, key, Tcl_NewStringObj(value, -1));
}

static int roster(void *data, Tcl_Interp *interp, int argc, Tcl_Obj *const *argv) {
    (void)argc;
    (void)argv;
    Json *response = json_request(data, "/api/providers?wait=1", NULL);
    Json *providers = member(response, "providers");
    if (!providers || !length(providers)) {
        if (response)
            json_object_put(response);
        return error(interp, "Magpie did not return a Providers roster");
    }
    Tcl_Obj *rows = Tcl_NewListObj(0, NULL);
    for (size_t i = 0; i < length(providers); ++i) {
        Json *provider = json_object_array_get_idx(providers, i);
        Json *account = member(provider, "account");
        Json *logins = member(account, "logins");
        Json *models = member(provider, "models");
        Tcl_Obj *row = Tcl_NewDictObj();
        Tcl_Obj *choices = Tcl_NewListObj(0, NULL);
        Tcl_Obj *enabled = Tcl_NewListObj(0, NULL);
        for (size_t j = 0; j < length(logins); ++j) {
            Json *login = json_object_array_get_idx(logins, j);
            if (json_object_get_boolean(member(login, "on")) && !json_object_get_boolean(member(login, "lapsed")))
                Tcl_ListObjAppendElement(interp, choices, Tcl_NewStringObj(text(login, "user"), -1));
        }
        for (size_t j = 0; j < length(models); ++j) {
            Json *model = json_object_array_get_idx(models, j);
            if (json_object_get_boolean(member(model, "on")))
                Tcl_ListObjAppendElement(interp, enabled, Tcl_NewStringObj(text(model, "id"), -1));
        }
        put_string(interp, row, "id", text(provider, "id"));
        put_string(interp, row, "name", text(provider, "name"));
        put_string(interp, row, "active", text(account, "user"));
        put_string(interp, row, "agent", text(account, "agent"));
        put(interp, row, "account_count", Tcl_NewIntObj((int)length(logins)));
        put(interp, row, "model_count", Tcl_NewIntObj((int)length(models)));
        put(interp, row, "accounts", choices);
        put(interp, row, "enabled_models", enabled);
        Tcl_ListObjAppendElement(interp, rows, row);
    }
    json_object_put(response);
    Tcl_SetObjResult(interp, rows);
    return OK;
}

static int change(void *data, Tcl_Interp *interp, int argc, Tcl_Obj *const argv[]) {
    if (argc != 4)
        return error(interp, "usage: native_switch provider agent account");
    const char *provider = Tcl_GetString(argv[1]);
    const char *agent = Tcl_GetString(argv[2]);
    const char *user = Tcl_GetString(argv[3]);
    if ((strcmp(provider, "fakeco") && strcmp(provider, "lite-fixture-alt")) || strcmp(provider, agent))
        return error(interp, "account switching is limited to the two disposable fixture providers");
    Json *payload = json_object_new_object();
    json_object_object_add(payload, "agent", json_object_new_string(agent));
    json_object_object_add(payload, "user", json_object_new_string(user));
    Json *result = json_request(data, "/api/login/switch", json_object_to_json_string_ext(payload, 0));
    json_object_put(payload);
    if (!result)
        return error(interp, "Magpie did not accept the account switch");
    json_object_put(result);
    return roster(data, interp, 0, NULL);
}

static int trace(void *data, Tcl_Interp *interp, int argc, Tcl_Obj *const argv[]) {
    if (argc < 2 || (argc - 2) % 3)
        return error(interp, "expected trace event and key/type/value triples");
    struct Client *client = data;
    Json *record = json_object_new_object();
    json_object_object_add(record, "event", json_object_new_string(Tcl_GetString(argv[1])));
    int result = OK;
    for (int i = 2; i < argc; i += 3) {
        const char *key = Tcl_GetString(argv[i]);
        const char *type = Tcl_GetString(argv[i + 1]);
        Tcl_Obj *value = argv[i + 2];
        Json *field;
        if (!strcmp(type, "list") || !strcmp(type, "ints")) {
            int count;
            Tcl_Obj **items;
            if (Tcl_ListObjGetElements(interp, value, &count, &items) != OK) {
                result = ERROR;
                break;
            }
            field = json_object_new_array();
            for (int j = 0; j < count; ++j) {
                if (!strcmp(type, "ints")) {
                    long long n;
                    if (Tcl_GetWideIntFromObj(interp, items[j], &n) != OK) {
                        result = ERROR;
                        break;
                    }
                    json_object_array_add(field, json_object_new_int64(n));
                } else {
                    json_object_array_add(field, json_object_new_string(Tcl_GetString(items[j])));
                }
            }
            if (result != OK) {
                json_object_put(field);
                break;
            }
        } else if (!strcmp(type, "int") || !strcmp(type, "bool")) {
            long long n;
            if (Tcl_GetWideIntFromObj(interp, value, &n) != OK) {
                result = ERROR;
                break;
            }
            field = !strcmp(type, "bool") ? json_object_new_boolean(n != 0) : json_object_new_int64(n);
        } else {
            field = json_object_new_string(Tcl_GetString(value));
        }
        json_object_object_add(record, key, field);
    }
    if (result == OK) {
        fprintf(client->trace, "%s\n", json_object_to_json_string_ext(record, 0));
        fflush(client->trace);
    }
    json_object_put(record);
    return result;
}

static void drop_client(void *data, Tcl_Interp *interp) {
    (void)interp;
    struct Client *client = data;
    if (client->curl)
        curl_easy_cleanup(client->curl);
    curl_slist_free_all(client->headers);
    if (client->trace)
        fclose(client->trace);
    free(client);
}

int Providers_Init(Tcl_Interp *interp) {
    const char *trace_path = Tcl_GetVar(interp, "::fixture_trace", GLOBAL_ONLY);
    if (!trace_path)
        return error(interp, "the disposable fixture must provide a trace path");
    char *line = NULL;
    size_t line_size = 0;
    if (getline(&line, &line_size, stdin) < 0) {
        free(line);
        return error(interp, "the disposable fixture must provide loopback credentials");
    }
    Json *input = json_tokener_parse(line);
    free(line);
    const char *address = text(input, "address");
    const char *key = text(input, "key");
    const char *port = address + (!strncmp(address, "127.0.0.1:", 10) ? 10 : 0);
    if (port == address || strlen(port) < 1 || strlen(port) > 5 ||
        strspn(port, "0123456789") != strlen(port) || atoi(port) < 1 || atoi(port) > 65535 ||
        strlen(key) != 32 || strspn(key, "0123456789abcdef") != 32) {
        if (input)
            json_object_put(input);
        return error(interp, "expected disposable loopback credentials");
    }
    struct Client *client = calloc(1, sizeof *client);
    if (!client) {
        json_object_put(input);
        return error(interp, "could not allocate the fixture API client");
    }
    client->curl = curl_easy_init();
    client->trace = fopen(trace_path, "a");
    if (!client->curl || !client->trace) {
        json_object_put(input);
        drop_client(client, interp);
        return error(interp, "could not start the fixture API client");
    }
    snprintf(client->origin, sizeof client->origin, "http://%s", address);
    char header[48], login[45], referer[35];
    snprintf(header, sizeof header, "Origin: %s", client->origin);
    snprintf(referer, sizeof referer, "%s/", client->origin);
    snprintf(login, sizeof login, "/?k=%s", key);
    json_object_put(input);
    client->headers = curl_slist_append(NULL, "Content-Type: application/json");
    struct curl_slist *headers = client->headers ? curl_slist_append(client->headers, header) : NULL;
    if (!headers) {
        drop_client(client, interp);
        return error(interp, "could not allocate the fixture headers");
    }
    client->headers = headers;
    curl_easy_setopt(client->curl, CURLOPT_HTTPHEADER, client->headers);
    curl_easy_setopt(client->curl, CURLOPT_REFERER, referer);
    curl_easy_setopt(client->curl, CURLOPT_NOPROXY, "*");
    curl_easy_setopt(client->curl, CURLOPT_PROTOCOLS_STR, "http");
    curl_easy_setopt(client->curl, CURLOPT_COOKIEFILE, "");
    curl_easy_setopt(client->curl, CURLOPT_TIMEOUT, 10L);
    curl_easy_setopt(client->curl, CURLOPT_WRITEFUNCTION, receive);
    struct Body login_body = {0};
    int authenticated = request(client, login, NULL, &login_body, 1);
    free(login_body.data);
    if (!authenticated) {
        drop_client(client, interp);
        return error(interp, "could not authenticate to the disposable Magpie fixture");
    }
    Tcl_SetVar(interp, "::fixture_origin", client->origin, GLOBAL_ONLY);
    Tcl_CreateObjCommand(interp, "native_roster", roster, client, NULL);
    Tcl_CreateObjCommand(interp, "native_switch", change, client, NULL);
    Tcl_CreateObjCommand(interp, "native_trace", trace, client, NULL);
    Tcl_CallWhenDeleted(interp, drop_client, client);
    return OK;
}
