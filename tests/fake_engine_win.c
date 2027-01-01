/* Windows fake engine for setup tests. Built into a real .exe at test time. */
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <windows.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int contains(const char *hay, size_t n, const char *needle) {
    size_t m = strlen(needle);
    size_t i;
    if (m == 0 || n < m) return 0;
    for (i = 0; i + m <= n; i++) {
        if (memcmp(hay + i, needle, m) == 0) return 1;
    }
    return 0;
}

static char *read_file(const char *path, size_t *out_n) {
    FILE *f = fopen(path, "rb");
    char *buf;
    long n;
    if (!f) return NULL;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return NULL; }
    n = ftell(f);
    if (n < 0) { fclose(f); return NULL; }
    rewind(f);
    buf = (char *)malloc((size_t)n + 1);
    if (!buf) { fclose(f); return NULL; }
    if (fread(buf, 1, (size_t)n, f) != (size_t)n) { free(buf); fclose(f); return NULL; }
    fclose(f);
    *out_n = (size_t)n;
    return buf;
}

static void send_all(SOCKET s, const char *text) {
    int left = (int)strlen(text);
    const char *p = text;
    while (left > 0) {
        int n = send(s, p, left, 0);
        if (n <= 0) return;
        p += n;
        left -= n;
    }
}

/* Closing a socket with unread bytes resets it, so the caller would lose the answer. */
static int read_request(SOCKET s, char *req, int size) {
    int n = 0, want = -1;
    while (n < size - 1) {
        char *end, *len;
        int got = recv(s, req + n, size - 1 - n, 0);
        if (got <= 0) break;
        n += got;
        req[n] = 0;
        end = strstr(req, "\r\n\r\n");
        if (!end) continue;
        if (want < 0) {
            char *p;
            for (p = req; p < end; p++) *p = (char)tolower((unsigned char)*p);
            len = strstr(req, "content-length:");
            want = (int)(end + 4 - req) + (len && len < end ? atoi(len + 15) : 0);
        }
        if (n >= want) break;
    }
    return n;
}

int main(int argc, char **argv) {
    const char *model_path = NULL;
    const char *host = "127.0.0.1";
    int port = 0;
    int i;
    size_t model_n = 0;
    char *model;
    const char *pid_file;
    WSADATA wsa;
    SOCKET server;
    struct sockaddr_in addr;

    for (i = 1; i < argc; i++) {
        if (strcmp(argv[i], "-m") == 0 && i + 1 < argc) model_path = argv[++i];
        else if (strcmp(argv[i], "--host") == 0 && i + 1 < argc) host = argv[++i];
        else if (strcmp(argv[i], "--port") == 0 && i + 1 < argc) port = atoi(argv[++i]);
    }
    if (!model_path || port <= 0) return 2;

    pid_file = getenv("FAKE_ENGINE_PID");
    if (pid_file && pid_file[0]) {
        FILE *pf = fopen(pid_file, "w");
        if (pf) {
            fprintf(pf, "%lu\n", (unsigned long)GetCurrentProcessId());
            fclose(pf);
        }
    }

    model = read_file(model_path, &model_n);
    if (!model) return 2;
    fprintf(stderr, "api_key=sk-fakeengine-secret-value\n");
    fflush(stderr);
    if (contains(model, model_n, "CRASH")) {
        free(model);
        return 2;
    }
    if (contains(model, model_n, "DELAY")) Sleep(11000);
    free(model);

    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return 2;
    server = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (server == INVALID_SOCKET) return 2;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((u_short)port);
    addr.sin_addr.s_addr = inet_addr(host);
    if (bind(server, (struct sockaddr *)&addr, sizeof(addr)) != 0) return 2;
    if (listen(server, 8) != 0) return 2;

    for (;;) {
        SOCKET client = accept(server, NULL, NULL);
        static char req[262144];
        int n;
        if (client == INVALID_SOCKET) continue;
        n = read_request(client, req, (int)sizeof(req));
        if (n > 0) {
            req[n] = 0;
            if (strncmp(req, "post", 4) == 0) {
                const char *body = "{\"choices\":[{\"message\":{\"content\":\"ready\"}}],\"usage\":{\"prompt_tokens\":2,\"completion_tokens\":1}}";
                char head[256];
                sprintf(head, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n", (int)strlen(body));
                send_all(client, head);
                send_all(client, body);
            } else {
                const char *body = "{\"status\":\"ok\"}";
                char head[256];
                sprintf(head, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n", (int)strlen(body));
                send_all(client, head);
                send_all(client, body);
            }
        }
        shutdown(client, SD_SEND);
        closesocket(client);
    }
}
