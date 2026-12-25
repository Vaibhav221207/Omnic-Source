/*
 * omnic_shared.h: shared data for C blocks in Omnic programs.
 *
 * Omnic includes this file at the top of every C block, so blocks call these
 * functions directly. Each C block is its own small program:
 *
 *   1. omnic_begin() reads the current shared data (JSON) from standard input.
 *   2. The block's statements run as the body of main().
 *   3. When the program ends, the new shared data is written to the file named
 *      by the OMNIC_SHARED_OUT environment variable.
 *
 * Reading:   shared_has, shared_is_null, shared_int, shared_num, shared_bool,
 *            shared_str, shared_len, shared_int_at, shared_num_at,
 *            shared_str_at, shared_bool_at
 * Writing:   shared_set_int, shared_set_num, shared_set_bool, shared_set_str,
 *            shared_set_null, shared_delete, shared_set_int_list,
 *            shared_set_num_list, shared_set_str_list
 * Nested:    shared_path_* versions of the above take a path such as
 *            "/config/sizes/2" (records by key, lists by position; write ~1
 *            for a / and ~0 for a ~ inside a key), plus shared_path_key,
 *            shared_path_new_list, and shared_path_new_record.
 *
 * A wrong type, a missing entry, or a value that cannot be shared stops the
 * program with a message naming the entry and the line in the .poly file.
 * Entries this block does not touch are passed on exactly as they arrived.
 *
 * On 64-bit Windows a crash (for example a bad pointer) is recorded with the
 * address where it happened, so Omnic can name the .poly line.
 *
 * Everything here is static, so the file can be included once per program
 * without a separate library.
 */
#ifndef OMNIC_SHARED_H
#define OMNIC_SHARED_H

#include <errno.h>
#include <math.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#define OMNIC_MAX_SAFE_INTEGER 9007199254740991LL
#define OMNIC_MAX_DEPTH 64
#define OMNIC_WHERE 512 /* room for a description such as shared["a"]["b"][3] */

enum { OMNIC_NULL, OMNIC_BOOL, OMNIC_NUMBER, OMNIC_TEXT, OMNIC_LIST, OMNIC_RECORD };

typedef struct omnic_value {
  int type;
  int boolean;
  double number;
  char *raw;        /* exact number text as received, or NULL once changed in C */
  char *text;       /* UTF-8 text */
  size_t length;    /* bytes in text */
  struct omnic_value **items;  /* list items, or record values */
  char **keys;                 /* record keys */
  size_t count;
} omnic_value;

static omnic_value *omnic_store;
static int omnic_failed;
static int omnic_started;

/* ----- failure ------------------------------------------------------------ */

static void omnic_write_text(FILE *out, const char *text, size_t length);

static void omnic_fail(const char *kind, int line, const char *format, ...) {
  char message[1024];
  va_list args;
  va_start(args, format);
  vsnprintf(message, sizeof message, format, args);
  va_end(args);
  fflush(stdout);
  fflush(stderr);
  omnic_failed = 1;
  const char *path = getenv("OMNIC_SHARED_OUT");
  FILE *out = path ? fopen(path, "wb") : NULL;
  if (out) {
    fputs("{\"error\":{\"kind\":\"", out);
    fputs(kind, out);
    fputs("\",\"message\":", out);
    omnic_write_text(out, message, strlen(message));
    fprintf(out, ",\"line\":%d}}", line > 0 ? line : 1);
    fclose(out);
  } else {
    fprintf(stderr, "omnic: %s\n", message);
  }
  _Exit(70);
}

static void *omnic_alloc(size_t size) {
  void *memory = calloc(1, size ? size : 1);
  if (!memory) {
    omnic_fail("runtime", 0, "Out of memory.");
  }
  return memory;
}

static char *omnic_copy(const char *text, size_t length) {
  char *copy = (char *)omnic_alloc(length + 1);
  memcpy(copy, text, length);
  copy[length] = '\0';
  return copy;
}

/* ----- reading JSON --------------------------------------------------------- */

typedef struct {
  const char *at;
  const char *end;
} omnic_reader;

static void omnic_bad_input(void) {
  omnic_fail("runtime", 0, "Omnic sent shared data this C program could not read.");
}

static void omnic_skip_space(omnic_reader *r) {
  while (r->at < r->end && (*r->at == ' ' || *r->at == '\n' || *r->at == '\r' || *r->at == '\t')) {
    r->at++;
  }
}

static void omnic_put_utf8(char *out, size_t *n, unsigned long code) {
  if (code < 0x80) {
    out[(*n)++] = (char)code;
  } else if (code < 0x800) {
    out[(*n)++] = (char)(0xC0 | (code >> 6));
    out[(*n)++] = (char)(0x80 | (code & 0x3F));
  } else if (code < 0x10000) {
    out[(*n)++] = (char)(0xE0 | (code >> 12));
    out[(*n)++] = (char)(0x80 | ((code >> 6) & 0x3F));
    out[(*n)++] = (char)(0x80 | (code & 0x3F));
  } else {
    out[(*n)++] = (char)(0xF0 | (code >> 18));
    out[(*n)++] = (char)(0x80 | ((code >> 12) & 0x3F));
    out[(*n)++] = (char)(0x80 | ((code >> 6) & 0x3F));
    out[(*n)++] = (char)(0x80 | (code & 0x3F));
  }
}

static unsigned long omnic_hex4(omnic_reader *r) {
  unsigned long value = 0;
  for (int i = 0; i < 4; i++) {
    if (r->at >= r->end) omnic_bad_input();
    char c = *r->at++;
    value <<= 4;
    if (c >= '0' && c <= '9') value |= (unsigned long)(c - '0');
    else if (c >= 'a' && c <= 'f') value |= (unsigned long)(c - 'a' + 10);
    else if (c >= 'A' && c <= 'F') value |= (unsigned long)(c - 'A' + 10);
    else omnic_bad_input();
  }
  return value;
}

static char *omnic_read_text(omnic_reader *r, size_t *length) {
  if (r->at >= r->end || *r->at != '"') omnic_bad_input();
  r->at++;
  /* Escapes never grow: each output character needs at most as many bytes. */
  char *out = (char *)omnic_alloc((size_t)(r->end - r->at) + 1);
  size_t n = 0;
  while (r->at < r->end && *r->at != '"') {
    char c = *r->at++;
    if (c != '\\') {
      out[n++] = c;
      continue;
    }
    if (r->at >= r->end) omnic_bad_input();
    c = *r->at++;
    switch (c) {
      case '"': out[n++] = '"'; break;
      case '\\': out[n++] = '\\'; break;
      case '/': out[n++] = '/'; break;
      case 'b': out[n++] = '\b'; break;
      case 'f': out[n++] = '\f'; break;
      case 'n': out[n++] = '\n'; break;
      case 'r': out[n++] = '\r'; break;
      case 't': out[n++] = '\t'; break;
      case 'u': {
        unsigned long code = omnic_hex4(r);
        if (code >= 0xD800 && code <= 0xDBFF) {
          if (r->end - r->at < 6 || r->at[0] != '\\' || r->at[1] != 'u') omnic_bad_input();
          r->at += 2;
          unsigned long low = omnic_hex4(r);
          if (low < 0xDC00 || low > 0xDFFF) omnic_bad_input();
          code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
        } else if (code >= 0xDC00 && code <= 0xDFFF) {
          omnic_bad_input();
        }
        omnic_put_utf8(out, &n, code);
        break;
      }
      default:
        omnic_bad_input();
    }
  }
  if (r->at >= r->end) omnic_bad_input();
  r->at++; /* closing quote */
  out[n] = '\0';
  *length = n;
  return out;
}

static omnic_value *omnic_read_value(omnic_reader *r, int depth);

static void omnic_append(omnic_value *container, char *key, omnic_value *item) {
  container->items = (omnic_value **)realloc(container->items, (container->count + 1) * sizeof *container->items);
  if (!container->items) omnic_fail("runtime", 0, "Out of memory.");
  if (container->type == OMNIC_RECORD) {
    container->keys = (char **)realloc(container->keys, (container->count + 1) * sizeof *container->keys);
    if (!container->keys) omnic_fail("runtime", 0, "Out of memory.");
    container->keys[container->count] = key;
  }
  container->items[container->count++] = item;
}

static omnic_value *omnic_read_value(omnic_reader *r, int depth) {
  if (depth > OMNIC_MAX_DEPTH + 1) omnic_bad_input();
  omnic_skip_space(r);
  if (r->at >= r->end) omnic_bad_input();
  omnic_value *value = (omnic_value *)omnic_alloc(sizeof *value);
  char c = *r->at;
  if (c == '{' || c == '[') {
    value->type = c == '{' ? OMNIC_RECORD : OMNIC_LIST;
    char close = c == '{' ? '}' : ']';
    r->at++;
    omnic_skip_space(r);
    if (r->at < r->end && *r->at == close) {
      r->at++;
      return value;
    }
    for (;;) {
      char *key = NULL;
      if (value->type == OMNIC_RECORD) {
        omnic_skip_space(r);
        size_t key_length;
        key = omnic_read_text(r, &key_length);
        omnic_skip_space(r);
        if (r->at >= r->end || *r->at != ':') omnic_bad_input();
        r->at++;
      }
      omnic_append(value, key, omnic_read_value(r, depth + 1));
      omnic_skip_space(r);
      if (r->at < r->end && *r->at == ',') {
        r->at++;
        continue;
      }
      if (r->at < r->end && *r->at == close) {
        r->at++;
        return value;
      }
      omnic_bad_input();
    }
  }
  if (c == '"') {
    value->type = OMNIC_TEXT;
    value->text = omnic_read_text(r, &value->length);
    return value;
  }
  if (r->end - r->at >= 4 && strncmp(r->at, "true", 4) == 0) {
    value->type = OMNIC_BOOL;
    value->boolean = 1;
    r->at += 4;
    return value;
  }
  if (r->end - r->at >= 5 && strncmp(r->at, "false", 5) == 0) {
    value->type = OMNIC_BOOL;
    r->at += 5;
    return value;
  }
  if (r->end - r->at >= 4 && strncmp(r->at, "null", 4) == 0) {
    value->type = OMNIC_NULL;
    r->at += 4;
    return value;
  }
  const char *start = r->at;
  while (r->at < r->end && strchr("+-0123456789.eE", *r->at)) r->at++;
  if (r->at == start) omnic_bad_input();
  value->type = OMNIC_NUMBER;
  value->raw = omnic_copy(start, (size_t)(r->at - start));
  value->number = strtod(value->raw, NULL);
  return value;
}

/* ----- writing JSON -------------------------------------------------------- */

static void omnic_write_text(FILE *out, const char *text, size_t length) {
  fputc('"', out);
  for (size_t i = 0; i < length; i++) {
    unsigned char c = (unsigned char)text[i];
    if (c == '"' || c == '\\') {
      fputc('\\', out);
      fputc(c, out);
    } else if (c < 0x20) {
      fprintf(out, "\\u%04x", c);
    } else {
      fputc(c, out);
    }
  }
  fputc('"', out);
}

static void omnic_write_number(FILE *out, const omnic_value *value) {
  if (value->raw) {
    fputs(value->raw, out);
    return;
  }
  double number = value->number;
  if (number == floor(number) && fabs(number) <= (double)OMNIC_MAX_SAFE_INTEGER) {
    /* Whole numbers are written without a decimal point, as JSON integers. */
    long long whole = (long long)number;
    char digits[32];
    int n = 0;
    unsigned long long magnitude = whole < 0 ? (unsigned long long)(-whole) : (unsigned long long)whole;
    do {
      digits[n++] = (char)('0' + (int)(magnitude % 10));
      magnitude /= 10;
    } while (magnitude);
    if (whole < 0) fputc('-', out);
    while (n) fputc(digits[--n], out);
    return;
  }
  char buffer[64];
  snprintf(buffer, sizeof buffer, "%.17g", number);
  fputs(buffer, out);
}

static void omnic_write_value(FILE *out, const omnic_value *value) {
  switch (value->type) {
    case OMNIC_NULL: fputs("null", out); break;
    case OMNIC_BOOL: fputs(value->boolean ? "true" : "false", out); break;
    case OMNIC_NUMBER: omnic_write_number(out, value); break;
    case OMNIC_TEXT: omnic_write_text(out, value->text, value->length); break;
    case OMNIC_LIST:
    case OMNIC_RECORD:
      fputc(value->type == OMNIC_LIST ? '[' : '{', out);
      for (size_t i = 0; i < value->count; i++) {
        if (i) fputc(',', out);
        if (value->type == OMNIC_RECORD) {
          omnic_write_text(out, value->keys[i], strlen(value->keys[i]));
          fputc(':', out);
        }
        omnic_write_value(out, value->items[i]);
      }
      fputc(value->type == OMNIC_LIST ? ']' : '}', out);
      break;
  }
}

static void omnic_finish(void) {
  if (omnic_failed || !omnic_started) return;
  fflush(stdout);
  fflush(stderr);
  const char *path = getenv("OMNIC_SHARED_OUT");
  FILE *out = path ? fopen(path, "wb") : NULL;
  if (!out) {
    fprintf(stderr, "omnic: could not write the shared data.\n");
    return;
  }
  fputs("{\"store\":", out);
  omnic_write_value(out, omnic_store);
  fputs("}", out);
  fclose(out);
}

/* ----- crashes (64-bit Windows) --------------------------------------------------- */

#if defined(_WIN64)
#include <stdint.h>
/* Windows functions, bound by their symbol names under names of our own, so
   they cannot clash with a block that includes <windows.h>. */
extern void *omnic_win_add_handler(unsigned long first, long (*handler)(void *)) __asm__("AddVectoredExceptionHandler");
extern void *omnic_win_module(const char *name) __asm__("GetModuleHandleA");
extern void *omnic_win_create_file(const char *name, unsigned long access, unsigned long share, void *security,
                                   unsigned long disposition, unsigned long flags, void *templ) __asm__("CreateFileA");
extern int omnic_win_write_file(void *file, const void *data, unsigned long size, unsigned long *written,
                                void *overlapped) __asm__("WriteFile");
extern int omnic_win_close(void *handle) __asm__("CloseHandle");

static const char *omnic_out_path;

static size_t omnic_decimal(char *out, unsigned long long value) {
  char digits[24];
  size_t n = 0, used = 0;
  do {
    digits[n++] = (char)('0' + (int)(value % 10));
    value /= 10;
  } while (value);
  while (n) out[used++] = digits[--n];
  return used;
}

/* Called by Windows when the program faults. It records the fault's address
   relative to the program's start, then lets Windows end the program as
   usual. It avoids the C library, which may be in a broken state. */
static long omnic_on_crash(void *pointers) {
  const char *record = *(const char *const *)pointers;            /* ExceptionRecord */
  unsigned int code = *(const unsigned int *)record;             /* ExceptionCode */
  if ((code & 0xF0000000u) != 0xC0000000u || !omnic_out_path) return 0;
  uintptr_t address = (uintptr_t) * (void *const *)(record + 16); /* ExceptionAddress */
  uintptr_t base = (uintptr_t)omnic_win_module(NULL);
  char text[96];
  size_t n = 0;
  memcpy(text, "{\"crash\":{\"code\":", 17);
  n = 17;
  n += omnic_decimal(text + n, code);
  memcpy(text + n, ",\"offset\":", 10);
  n += 10;
  n += omnic_decimal(text + n, (unsigned long long)(address - base));
  memcpy(text + n, "}}", 2);
  n += 2;
  void *file = omnic_win_create_file(omnic_out_path, 0x40000000UL /* write */, 0, NULL, 2 /* always create */,
                                     0x80 /* normal */, NULL);
  if (file != (void *)(intptr_t)-1) {
    unsigned long written;
    omnic_win_write_file(file, text, (unsigned long)n, &written, NULL);
    omnic_win_close(file);
  }
  return 0; /* keep searching: Windows ends the program */
}
#endif

/* ----- start ----------------------------------------------------------------- */

#ifdef _WIN32
extern unsigned int omnic_win_error_mode(unsigned int mode) __asm__("SetErrorMode");
#endif

static void omnic_begin(void) {
#ifdef _WIN32
  /* A crash ends the program quietly; Omnic reports it with the .poly line.
     Without this Windows opens an "Application Error" window that waits for
     a click. 0x0001 = no critical-error boxes, 0x0002 = no crash window. */
  omnic_win_error_mode(0x0001 | 0x0002);
#endif
#if defined(_WIN64)
  omnic_out_path = getenv("OMNIC_SHARED_OUT");
  omnic_win_add_handler(1, omnic_on_crash);
#endif
  setvbuf(stdout, NULL, _IONBF, 0); /* show output as it happens */
  setvbuf(stderr, NULL, _IONBF, 0);
#ifdef _WIN32
  _setmode(_fileno(stdin), _O_BINARY);
#endif
  size_t size = 0, capacity = 4096;
  char *input = (char *)omnic_alloc(capacity);
  size_t got;
  while ((got = fread(input + size, 1, capacity - size, stdin)) > 0) {
    size += got;
    if (size == capacity) {
      capacity *= 2;
      input = (char *)realloc(input, capacity);
      if (!input) omnic_fail("runtime", 0, "Out of memory.");
    }
  }
  omnic_reader reader = {input, input + size};
  omnic_store = omnic_read_value(&reader, 0);
  if (omnic_store->type != OMNIC_RECORD) omnic_bad_input();
  omnic_started = 1;
  atexit(omnic_finish);
}

/* ----- lookup ------------------------------------------------------------------ */

static const char *omnic_type_name(const omnic_value *value) {
  switch (value->type) {
    case OMNIC_NULL: return "null";
    case OMNIC_BOOL: return "a boolean";
    case OMNIC_NUMBER: return "a number";
    case OMNIC_TEXT: return "text";
    case OMNIC_LIST: return "a list";
    default: return "a record";
  }
}

static long omnic_find(const char *key) {
  for (size_t i = 0; i < omnic_store->count; i++) {
    if (strcmp(omnic_store->keys[i], key) == 0) return (long)i;
  }
  return -1;
}

/* "shared[\"key\"]", the description used in messages. */
static const char *omnic_key_where(char *where, const char *key) {
  snprintf(where, OMNIC_WHERE, "shared[\"%s\"]", key ? key : "(null)");
  return where;
}

static omnic_value *omnic_entry(const char *key, int line) {
  long index = omnic_find(key);
  if (index < 0) omnic_fail("shared", line, "shared[\"%s\"] does not exist.", key);
  return omnic_store->items[index];
}

static omnic_value *omnic_expect(omnic_value *value, int type, const char *key, int line, const char *wanted) {
  if (value->type != type) {
    omnic_fail("shared", line, "shared[\"%s\"] is %s, not %s.", key, omnic_type_name(value), wanted);
  }
  return value;
}

static long long omnic_whole_where(const omnic_value *value, const char *where, int line) {
  if (value->number != floor(value->number) || fabs(value->number) > (double)OMNIC_MAX_SAFE_INTEGER) {
    omnic_fail("shared", line, "%s is %.17g, not a whole number.", where, value->number);
  }
  return (long long)value->number;
}

static long long omnic_whole(const omnic_value *value, const char *key, int line) {
  char where[OMNIC_WHERE];
  return omnic_whole_where(value, omnic_key_where(where, key), line);
}

static omnic_value *omnic_item(const char *key, size_t index, int line) {
  omnic_value *list = omnic_expect(omnic_entry(key, line), OMNIC_LIST, key, line, "a list");
  if (index >= list->count) {
    omnic_fail("shared", line, "shared[\"%s\"] has %lu items; there is no item %lu.", key,
               (unsigned long)list->count, (unsigned long)index);
  }
  return list->items[index];
}

/* ----- reading ------------------------------------------------------------------ */

static int omnic_has(const char *key, int line) {
  (void)line;
  return omnic_find(key) >= 0;
}

static int omnic_is_null(const char *key, int line) {
  return omnic_entry(key, line)->type == OMNIC_NULL;
}

static long long omnic_get_int(const char *key, int line) {
  return omnic_whole(omnic_expect(omnic_entry(key, line), OMNIC_NUMBER, key, line, "a number"), key, line);
}

static double omnic_get_num(const char *key, int line) {
  return omnic_expect(omnic_entry(key, line), OMNIC_NUMBER, key, line, "a number")->number;
}

static int omnic_get_bool(const char *key, int line) {
  return omnic_expect(omnic_entry(key, line), OMNIC_BOOL, key, line, "a boolean")->boolean;
}

static const char *omnic_get_str(const char *key, int line) {
  return omnic_expect(omnic_entry(key, line), OMNIC_TEXT, key, line, "text")->text;
}

static size_t omnic_get_len(const char *key, int line) {
  return omnic_expect(omnic_entry(key, line), OMNIC_LIST, key, line, "a list")->count;
}

static long long omnic_get_int_at(const char *key, size_t index, int line) {
  omnic_value *item = omnic_item(key, index, line);
  if (item->type != OMNIC_NUMBER) {
    omnic_fail("shared", line, "shared[\"%s\"][%lu] is %s, not a number.", key, (unsigned long)index,
               omnic_type_name(item));
  }
  return omnic_whole(item, key, line);
}

static double omnic_get_num_at(const char *key, size_t index, int line) {
  omnic_value *item = omnic_item(key, index, line);
  if (item->type != OMNIC_NUMBER) {
    omnic_fail("shared", line, "shared[\"%s\"][%lu] is %s, not a number.", key, (unsigned long)index,
               omnic_type_name(item));
  }
  return item->number;
}

static const char *omnic_get_str_at(const char *key, size_t index, int line) {
  omnic_value *item = omnic_item(key, index, line);
  if (item->type != OMNIC_TEXT) {
    omnic_fail("shared", line, "shared[\"%s\"][%lu] is %s, not text.", key, (unsigned long)index,
               omnic_type_name(item));
  }
  return item->text;
}

static int omnic_get_bool_at(const char *key, size_t index, int line) {
  omnic_value *item = omnic_item(key, index, line);
  if (item->type != OMNIC_BOOL) {
    omnic_fail("shared", line, "shared[\"%s\"][%lu] is %s, not a boolean.", key, (unsigned long)index,
               omnic_type_name(item));
  }
  return item->boolean;
}

/* ----- writing ------------------------------------------------------------------ */

static void omnic_put(const char *key, omnic_value *value, int line) {
  if (!key) omnic_fail("shared", line, "A shared key cannot be NULL.");
  long index = omnic_find(key);
  if (index >= 0) {
    omnic_store->items[index] = value;
  } else {
    omnic_append(omnic_store, omnic_copy(key, strlen(key)), value);
  }
}

static omnic_value *omnic_number_value(double number, const char *where, int line) {
  if (!isfinite(number)) {
    omnic_fail("shared", line, "%s would be %g; only finite numbers can be shared.", where, number);
  }
  if (number == floor(number) && fabs(number) > (double)OMNIC_MAX_SAFE_INTEGER) {
    omnic_fail("shared", line,
               "%s would be %.17g, outside the whole-number range JavaScript can represent exactly.",
               where, number);
  }
  omnic_value *value = (omnic_value *)omnic_alloc(sizeof *value);
  value->type = OMNIC_NUMBER;
  value->number = number;
  return value;
}

static omnic_value *omnic_int_value(long long number, const char *where, int line) {
  if (number > OMNIC_MAX_SAFE_INTEGER || number < -OMNIC_MAX_SAFE_INTEGER) {
    omnic_fail("shared", line,
               "%s would be outside the whole-number range JavaScript can represent exactly (+/-%lld).",
               where, OMNIC_MAX_SAFE_INTEGER);
  }
  return omnic_number_value((double)number, where, line);
}

static int omnic_valid_utf8(const unsigned char *text) {
  while (*text) {
    unsigned char c = *text;
    int extra = c < 0x80 ? 0 : (c >> 5) == 0x6 ? 1 : (c >> 4) == 0xE ? 2 : (c >> 3) == 0x1E ? 3 : -1;
    if (extra < 0) return 0;
    for (int i = 1; i <= extra; i++) {
      if ((text[i] & 0xC0) != 0x80) return 0;
    }
    text += extra + 1;
  }
  return 1;
}

static omnic_value *omnic_text_value(const char *text, const char *where, int line) {
  if (!text) omnic_fail("shared", line, "%s would be NULL; use a set_null function for no value.", where);
  if (!omnic_valid_utf8((const unsigned char *)text)) {
    omnic_fail("shared", line, "%s would hold text that is not valid UTF-8.", where);
  }
  omnic_value *value = (omnic_value *)omnic_alloc(sizeof *value);
  value->type = OMNIC_TEXT;
  value->length = strlen(text);
  value->text = omnic_copy(text, value->length);
  return value;
}

static void omnic_set_int(const char *key, long long number, int line) {
  char where[OMNIC_WHERE];
  omnic_put(key, omnic_int_value(number, omnic_key_where(where, key), line), line);
}

static void omnic_set_num(const char *key, double number, int line) {
  char where[OMNIC_WHERE];
  omnic_put(key, omnic_number_value(number, omnic_key_where(where, key), line), line);
}

static void omnic_set_bool(const char *key, int flag, int line) {
  omnic_value *value = (omnic_value *)omnic_alloc(sizeof *value);
  value->type = OMNIC_BOOL;
  value->boolean = flag != 0;
  omnic_put(key, value, line);
}

static void omnic_set_str(const char *key, const char *text, int line) {
  char where[OMNIC_WHERE];
  omnic_put(key, omnic_text_value(text, omnic_key_where(where, key), line), line);
}

static void omnic_set_null(const char *key, int line) {
  omnic_put(key, (omnic_value *)omnic_alloc(sizeof(omnic_value)), line);
}

static void omnic_delete(const char *key, int line) {
  (void)line;
  long index = omnic_find(key);
  if (index < 0) return;
  for (size_t i = (size_t)index; i + 1 < omnic_store->count; i++) {
    omnic_store->items[i] = omnic_store->items[i + 1];
    omnic_store->keys[i] = omnic_store->keys[i + 1];
  }
  omnic_store->count--;
}

static omnic_value *omnic_new_list(void) {
  omnic_value *list = (omnic_value *)omnic_alloc(sizeof *list);
  list->type = OMNIC_LIST;
  return list;
}

static void omnic_set_int_list(const char *key, const long long *values, size_t count, int line) {
  char where[OMNIC_WHERE];
  omnic_value *list = omnic_new_list();
  for (size_t i = 0; i < count; i++) {
    snprintf(where, sizeof where, "shared[\"%s\"][%lu]", key, (unsigned long)i);
    omnic_append(list, NULL, omnic_int_value(values[i], where, line));
  }
  omnic_put(key, list, line);
}

static void omnic_set_num_list(const char *key, const double *values, size_t count, int line) {
  char where[OMNIC_WHERE];
  omnic_value *list = omnic_new_list();
  for (size_t i = 0; i < count; i++) {
    snprintf(where, sizeof where, "shared[\"%s\"][%lu]", key, (unsigned long)i);
    omnic_append(list, NULL, omnic_number_value(values[i], where, line));
  }
  omnic_put(key, list, line);
}

static void omnic_set_str_list(const char *key, const char *const *values, size_t count, int line) {
  char where[OMNIC_WHERE];
  omnic_value *list = omnic_new_list();
  for (size_t i = 0; i < count; i++) {
    snprintf(where, sizeof where, "shared[\"%s\"][%lu]", key, (unsigned long)i);
    omnic_append(list, NULL, omnic_text_value(values[i], where, line));
  }
  omnic_put(key, list, line);
}

/* ----- nested values by path ----------------------------------------------------- */

/* Split "/a/b/2" into segments; ~1 means / and ~0 means ~ (as in JSON Pointer). */
static int omnic_split(const char *path, char **segments, int line) {
  if (!path || path[0] != '/') {
    omnic_fail("shared", line, "A shared path starts with /, for example \"/config/size\"; got \"%s\".",
               path ? path : "(null)");
  }
  int count = 0;
  const char *at = path + 1;
  for (;;) {
    if (count >= OMNIC_MAX_DEPTH) omnic_fail("shared", line, "The path \"%s\" is nested too deeply.", path);
    const char *end = strchr(at, '/');
    size_t length = end ? (size_t)(end - at) : strlen(at);
    char *segment = (char *)omnic_alloc(length + 1);
    size_t n = 0;
    for (size_t i = 0; i < length; i++) {
      if (at[i] == '~' && i + 1 < length && (at[i + 1] == '0' || at[i + 1] == '1')) {
        segment[n++] = at[i + 1] == '0' ? '~' : '/';
        i++;
      } else {
        segment[n++] = at[i];
      }
    }
    segment[n] = '\0';
    segments[count++] = segment;
    if (!end) break;
    at = end + 1;
  }
  return count;
}

static int omnic_position(const char *segment, size_t *index) {
  if (!segment[0] || (segment[0] == '0' && segment[1])) return 0;
  size_t value = 0;
  for (const char *c = segment; *c; c++) {
    if (*c < '0' || *c > '9') return 0;
    value = value * 10 + (size_t)(*c - '0');
    if (value > 1000000000u) return 0;
  }
  *index = value;
  return 1;
}

static void omnic_where_add(char *where, const omnic_value *container, const char *segment) {
  size_t used = strlen(where);
  if (used >= OMNIC_WHERE - 1) return;
  if (container->type == OMNIC_LIST) snprintf(where + used, OMNIC_WHERE - used, "[%s]", segment);
  else snprintf(where + used, OMNIC_WHERE - used, "[\"%s\"]", segment);
}

static long omnic_find_in(const omnic_value *record, const char *key) {
  for (size_t i = 0; i < record->count; i++) {
    if (strcmp(record->keys[i], key) == 0) return (long)i;
  }
  return -1;
}

/* Follow segments from the store. With `strict` 0, return NULL instead of failing. */
static omnic_value *omnic_follow(char **segments, int count, int line, char *where, int strict) {
  strcpy(where, "shared");
  omnic_value *current = omnic_store;
  for (int i = 0; i < count; i++) {
    omnic_value *container = current;
    omnic_where_add(where, container, segments[i]);
    if (container->type == OMNIC_RECORD) {
      long found = omnic_find_in(container, segments[i]);
      if (found < 0) {
        if (!strict) return NULL;
        omnic_fail("shared", line, "%s does not exist.", where);
      }
      current = container->items[found];
    } else if (container->type == OMNIC_LIST) {
      size_t index;
      if (!omnic_position(segments[i], &index)) {
        if (!strict) return NULL;
        omnic_fail("shared", line, "%s: a list position must be a whole number such as 0.", where);
      }
      if (index >= container->count) {
        if (!strict) return NULL;
        omnic_fail("shared", line, "%s does not exist; the list has %lu items.", where,
                   (unsigned long)container->count);
      }
      current = container->items[index];
    } else {
      if (!strict) return NULL;
      omnic_fail("shared", line, "%s cannot be looked up: the value it is in is %s.", where,
                 omnic_type_name(container));
    }
  }
  return current;
}

static omnic_value *omnic_path_value(const char *path, int line, char *where) {
  char *segments[OMNIC_MAX_DEPTH];
  int count = omnic_split(path, segments, line);
  return omnic_follow(segments, count, line, where, 1);
}

static omnic_value *omnic_path_typed(const char *path, int type, const char *wanted, int line, char *where) {
  omnic_value *value = omnic_path_value(path, line, where);
  if (value->type != type) omnic_fail("shared", line, "%s is %s, not %s.", where, omnic_type_name(value), wanted);
  return value;
}

static int omnic_path_has(const char *path, int line) {
  char *segments[OMNIC_MAX_DEPTH];
  char where[OMNIC_WHERE];
  int count = omnic_split(path, segments, line);
  return omnic_follow(segments, count, line, where, 0) != NULL;
}

static int omnic_path_is_null(const char *path, int line) {
  char where[OMNIC_WHERE];
  return omnic_path_value(path, line, where)->type == OMNIC_NULL;
}

static long long omnic_path_int(const char *path, int line) {
  char where[OMNIC_WHERE];
  return omnic_whole_where(omnic_path_typed(path, OMNIC_NUMBER, "a number", line, where), where, line);
}

static double omnic_path_num(const char *path, int line) {
  char where[OMNIC_WHERE];
  return omnic_path_typed(path, OMNIC_NUMBER, "a number", line, where)->number;
}

static int omnic_path_bool(const char *path, int line) {
  char where[OMNIC_WHERE];
  return omnic_path_typed(path, OMNIC_BOOL, "a boolean", line, where)->boolean;
}

static const char *omnic_path_str(const char *path, int line) {
  char where[OMNIC_WHERE];
  return omnic_path_typed(path, OMNIC_TEXT, "text", line, where)->text;
}

/* The number of items in a list, or of keys in a record. */
static size_t omnic_path_len(const char *path, int line) {
  char where[OMNIC_WHERE];
  omnic_value *value = omnic_path_value(path, line, where);
  if (value->type != OMNIC_LIST && value->type != OMNIC_RECORD) {
    omnic_fail("shared", line, "%s is %s, not a list or a record.", where, omnic_type_name(value));
  }
  return value->count;
}

/* The name of key number `index` in a record, in order. */
static const char *omnic_path_key(const char *path, size_t index, int line) {
  char where[OMNIC_WHERE];
  omnic_value *record = omnic_path_typed(path, OMNIC_RECORD, "a record", line, where);
  if (index >= record->count) {
    omnic_fail("shared", line, "%s has %lu keys; there is no key %lu.", where, (unsigned long)record->count,
               (unsigned long)index);
  }
  return record->keys[index];
}

/* Put a value at a path. Its container must exist. In a list, the position
   must be an existing item or the next one (which appends). */
static void omnic_path_put(const char *path, omnic_value *value, int line) {
  char *segments[OMNIC_MAX_DEPTH];
  char where[OMNIC_WHERE];
  int count = omnic_split(path, segments, line);
  omnic_value *parent = omnic_follow(segments, count - 1, line, where, 1);
  const char *last = segments[count - 1];
  omnic_where_add(where, parent, last);
  if (parent->type == OMNIC_RECORD) {
    long found = omnic_find_in(parent, last);
    if (found >= 0) parent->items[found] = value;
    else omnic_append(parent, omnic_copy(last, strlen(last)), value);
  } else if (parent->type == OMNIC_LIST) {
    size_t index;
    if (!omnic_position(last, &index)) {
      omnic_fail("shared", line, "%s: a list position must be a whole number such as 0.", where);
    }
    if (index < parent->count) parent->items[index] = value;
    else if (index == parent->count) omnic_append(parent, NULL, value);
    else omnic_fail("shared", line, "%s is past the end of a list with %lu items; add items in order.", where,
                    (unsigned long)parent->count);
  } else {
    omnic_fail("shared", line, "%s cannot be set: the value it is in is %s.", where, omnic_type_name(parent));
  }
}

/* The description of a path for messages, without looking anything up. */
static const char *omnic_path_where(char *where, const char *path) {
  snprintf(where, OMNIC_WHERE, "shared at \"%s\"", path ? path : "(null)");
  return where;
}

static void omnic_path_set_int(const char *path, long long number, int line) {
  char where[OMNIC_WHERE];
  omnic_path_put(path, omnic_int_value(number, omnic_path_where(where, path), line), line);
}

static void omnic_path_set_num(const char *path, double number, int line) {
  char where[OMNIC_WHERE];
  omnic_path_put(path, omnic_number_value(number, omnic_path_where(where, path), line), line);
}

static void omnic_path_set_bool(const char *path, int flag, int line) {
  omnic_value *value = (omnic_value *)omnic_alloc(sizeof *value);
  value->type = OMNIC_BOOL;
  value->boolean = flag != 0;
  omnic_path_put(path, value, line);
}

static void omnic_path_set_str(const char *path, const char *text, int line) {
  char where[OMNIC_WHERE];
  omnic_path_put(path, omnic_text_value(text, omnic_path_where(where, path), line), line);
}

static void omnic_path_set_null(const char *path, int line) {
  omnic_path_put(path, (omnic_value *)omnic_alloc(sizeof(omnic_value)), line);
}

static void omnic_path_new_list(const char *path, int line) {
  omnic_path_put(path, omnic_new_list(), line);
}

static void omnic_path_new_record(const char *path, int line) {
  omnic_value *record = (omnic_value *)omnic_alloc(sizeof *record);
  record->type = OMNIC_RECORD;
  omnic_path_put(path, record, line);
}

/* Remove a key from a record or an item from a list. Missing: nothing happens. */
static void omnic_path_delete(const char *path, int line) {
  char *segments[OMNIC_MAX_DEPTH];
  char where[OMNIC_WHERE];
  int count = omnic_split(path, segments, line);
  omnic_value *parent = omnic_follow(segments, count - 1, line, where, 0);
  if (!parent) return;
  const char *last = segments[count - 1];
  size_t index = 0;
  if (parent->type == OMNIC_RECORD) {
    long found = omnic_find_in(parent, last);
    if (found < 0) return;
    index = (size_t)found;
  } else if (parent->type == OMNIC_LIST) {
    if (!omnic_position(last, &index) || index >= parent->count) return;
  } else {
    return;
  }
  for (size_t i = index; i + 1 < parent->count; i++) {
    parent->items[i] = parent->items[i + 1];
    if (parent->keys) parent->keys[i] = parent->keys[i + 1];
  }
  parent->count--;
}

/* ----- the names blocks use ------------------------------------------------------ */
/* Each passes __LINE__, which Omnic maps to the line in the .poly file. */

#define shared_has(key) omnic_has((key), __LINE__)
#define shared_is_null(key) omnic_is_null((key), __LINE__)
#define shared_int(key) omnic_get_int((key), __LINE__)
#define shared_num(key) omnic_get_num((key), __LINE__)
#define shared_bool(key) omnic_get_bool((key), __LINE__)
#define shared_str(key) omnic_get_str((key), __LINE__)
#define shared_len(key) omnic_get_len((key), __LINE__)
#define shared_int_at(key, index) omnic_get_int_at((key), (index), __LINE__)
#define shared_num_at(key, index) omnic_get_num_at((key), (index), __LINE__)
#define shared_str_at(key, index) omnic_get_str_at((key), (index), __LINE__)
#define shared_bool_at(key, index) omnic_get_bool_at((key), (index), __LINE__)
#define shared_set_int(key, value) omnic_set_int((key), (value), __LINE__)
#define shared_set_num(key, value) omnic_set_num((key), (value), __LINE__)
#define shared_set_bool(key, value) omnic_set_bool((key), (value), __LINE__)
#define shared_set_str(key, value) omnic_set_str((key), (value), __LINE__)
#define shared_set_null(key) omnic_set_null((key), __LINE__)
#define shared_delete(key) omnic_delete((key), __LINE__)
#define shared_set_int_list(key, values, count) omnic_set_int_list((key), (values), (count), __LINE__)
#define shared_set_num_list(key, values, count) omnic_set_num_list((key), (values), (count), __LINE__)
#define shared_set_str_list(key, values, count) omnic_set_str_list((key), (values), (count), __LINE__)

#define shared_path_has(path) omnic_path_has((path), __LINE__)
#define shared_path_is_null(path) omnic_path_is_null((path), __LINE__)
#define shared_path_int(path) omnic_path_int((path), __LINE__)
#define shared_path_num(path) omnic_path_num((path), __LINE__)
#define shared_path_bool(path) omnic_path_bool((path), __LINE__)
#define shared_path_str(path) omnic_path_str((path), __LINE__)
#define shared_path_len(path) omnic_path_len((path), __LINE__)
#define shared_path_key(path, index) omnic_path_key((path), (index), __LINE__)
#define shared_path_set_int(path, value) omnic_path_set_int((path), (value), __LINE__)
#define shared_path_set_num(path, value) omnic_path_set_num((path), (value), __LINE__)
#define shared_path_set_bool(path, value) omnic_path_set_bool((path), (value), __LINE__)
#define shared_path_set_str(path, value) omnic_path_set_str((path), (value), __LINE__)
#define shared_path_set_null(path) omnic_path_set_null((path), __LINE__)
#define shared_path_new_list(path) omnic_path_new_list((path), __LINE__)
#define shared_path_new_record(path) omnic_path_new_record((path), __LINE__)
#define shared_path_delete(path) omnic_path_delete((path), __LINE__)

#endif /* OMNIC_SHARED_H */
