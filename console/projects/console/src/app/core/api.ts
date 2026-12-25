import {HttpClient, HttpContext, HttpErrorResponse, HttpHeaders, HttpParams, HttpResourceRef, HttpResponse, httpResource} from '@angular/common/http';
import {Injectable, Signal, inject} from '@angular/core';
import {Observable, catchError, firstValueFrom, map, throwError} from 'rxjs';
import type {Problem, paths} from 'baton-ui/core';

// A typed client over HttpClient, built only from the generated contract types: every path, parameter, body and
// answer comes from contracts/openapi.yaml through baton-ui's schema.ts.

type Method = 'get' | 'post' | 'put' | 'patch' | 'delete';
type PathsWith<M extends Method> = {[P in keyof paths]: paths[P][M] extends {responses: unknown} ? P : never}[keyof paths];
type Operation<P extends keyof paths, M extends Method> = paths[P][M];

type ParamsOf<O, Where extends 'path' | 'query' | 'header'> = O extends {parameters: infer Parameters}
  ? Parameters extends Partial<Record<Where, infer X>>
    ? [Exclude<X, undefined>] extends [never]
      ? never
      : Exclude<X, undefined>
    : never
  : never;
type BodyOf<O> = O extends {requestBody?: infer R} ? NonNullable<R> : never;
type JsonBody<O> = [BodyOf<O>] extends [never]
  ? never
  : BodyOf<O> extends {content: {'application/json': infer B}}
    ? B
    : BodyOf<O> extends {content: {'application/x-www-form-urlencoded': infer F}}
      ? F
      : never;
type JsonOf<R> = R extends {content: {'application/json': infer J}} ? J : R extends {content: {'application/problem+json': unknown}} ? never : void;
type Responses<O> = O extends {responses: infer R} ? R : never;
export type Answer<P extends keyof paths, M extends Method> =
  Responses<Operation<P, M>> extends infer R
    ? R extends {200: infer A}
      ? JsonOf<A>
      : R extends {201: infer A}
        ? JsonOf<A>
        : R extends {202: infer A}
          ? JsonOf<A>
          : void
    : never;

type OptionalKeys<T> = [T] extends [never] ? {path?: never} : {path: T};
type QueryKeys<T> = [T] extends [never] ? {query?: never} : {query?: T};
type BodyKeys<T> = [T] extends [never] ? {body?: never} : {body: T};

export type ReadOptions<P extends keyof paths> = OptionalKeys<ParamsOf<Operation<P, 'get'>, 'path'>> &
  QueryKeys<ParamsOf<Operation<P, 'get'>, 'query'>> & {headers?: Record<string, string>; context?: HttpContext};
export type WriteOptions<P extends keyof paths, M extends Exclude<Method, 'get'>> = OptionalKeys<ParamsOf<Operation<P, M>, 'path'>> &
  QueryKeys<ParamsOf<Operation<P, M>, 'query'>> &
  BodyKeys<JsonBody<Operation<P, M>>> & {
    /** Reused when the same action is retried, so the server answers it once (ADR 0014). */
    idempotencyKey?: string;
    /** The version read, for versioned writes. */
    ifMatch?: string | number;
    headers?: Record<string, string>;
    context?: HttpContext;
  };

/**
 * A failure as the console handles it: the problem detail, or a network failure with no answer, with the request id
 * baton answered with and the moment it arrived, which Copy details gives the reader's admin.
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly problem: Problem | null,
    readonly requestId: string | null,
    readonly at: Date = new Date(),
  ) {
    super(problem ? `${problem.status} ${problem.type}` : `HTTP ${status}`);
  }

  /** No answer at all: baton did not answer, or the browser is offline. */
  get unreachable(): boolean {
    return this.status === 0;
  }
}

/** Turns an HttpClient failure into an ApiError with the problem detail the server sent. */
export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  if (error instanceof HttpErrorResponse) {
    const body = error.error as unknown;
    const problem = body && typeof body === 'object' && 'type' in body && 'status' in body ? (body as Problem) : null;
    // baton's server names the request in the problem's instance; a proxy in front of it may send the header.
    return new ApiError(error.status, problem, error.headers?.get('X-Request-Id') ?? problem?.instance ?? null);
  }
  return new ApiError(0, null, null);
}

function fill(path: string, params: Record<string, unknown> | undefined): string {
  return path.replace(/\{([^}]+)\}/g, (_, name: string) => {
    const value = params?.[name];
    if (value === undefined || value === null) throw new Error(`Missing path parameter ${name} for ${path}`);
    // Project keys and item ids keep their slash and colon readable; everything else is encoded.
    return encodeURIComponent(String(value));
  });
}

function query(params: Record<string, unknown> | undefined): HttpParams {
  let out = new HttpParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value === undefined || value === null || value === '') continue;
    if (Array.isArray(value)) for (const one of value) out = out.append(key, String(one));
    else out = out.set(key, String(value));
  }
  return out;
}

/** A fresh idempotency key for one action the reader takes. */
/** Every item of a paged list: reads the first page, then each next_cursor until there is none. */
export async function everyPage<T>(read: (cursor: string | undefined) => Observable<{readonly items: readonly T[]; readonly next_cursor?: string | null}>): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | undefined;
  do {
    const page = await firstValueFrom(read(cursor));
    items.push(...page.items);
    cursor = page.next_cursor ?? undefined;
  } while (cursor);
  return items;
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

@Injectable({providedIn: 'root'})
export class BatonApi {
  private readonly http = inject(HttpClient);

  /** The URL of a read, for links and for httpResource. */
  url<P extends PathsWith<'get'>>(path: P, options: ReadOptions<P> = {} as ReadOptions<P>): string {
    const filled = fill(path, (options as {path?: Record<string, unknown>}).path);
    const search = query((options as {query?: Record<string, unknown>}).query).toString();
    return search ? `${filled}?${search}` : filled;
  }

  get<P extends PathsWith<'get'>>(path: P, options: ReadOptions<P> = {} as ReadOptions<P>): Observable<Answer<P, 'get'>> {
    const {headers, context} = options;
    return this.http
      .get<Answer<P, 'get'>>(fill(path, (options as {path?: Record<string, unknown>}).path), {
        params: query((options as {query?: Record<string, unknown>}).query),
        headers: new HttpHeaders(headers ?? {}),
        context,
      })
      .pipe(catchError((error: unknown) => throwError(() => toApiError(error))));
  }

  /** A read as a signal resource; `request` returns undefined to wait (for example until a project is known). */
  resource<P extends PathsWith<'get'>>(request: () => {path: P; options?: ReadOptions<P>} | undefined): HttpResourceRef<Answer<P, 'get'> | undefined> {
    return httpResource<Answer<P, 'get'>>(() => {
      const next = request();
      return next ? this.url(next.path, next.options) : undefined;
    });
  }

  post<P extends PathsWith<'post'>>(path: P, options: WriteOptions<P, 'post'>): Observable<Answer<P, 'post'>> {
    return this.write('POST', path, options);
  }

  put<P extends PathsWith<'put'>>(path: P, options: WriteOptions<P, 'put'>): Observable<Answer<P, 'put'>> {
    return this.write('PUT', path, options);
  }

  patch<P extends PathsWith<'patch'>>(path: P, options: WriteOptions<P, 'patch'>): Observable<Answer<P, 'patch'>> {
    return this.write('PATCH', path, options);
  }

  delete<P extends PathsWith<'delete'>>(path: P, options: WriteOptions<P, 'delete'>): Observable<Answer<P, 'delete'>> {
    return this.write('DELETE', path, options);
  }

  /** A read with its headers: ETags of versioned records, and the journal position of every read of state. */
  getWithHeaders<P extends PathsWith<'get'>>(
    path: P,
    options: ReadOptions<P> = {} as ReadOptions<P>,
  ): Observable<{body: Answer<P, 'get'>; etag: string | null; position: number | null; asOf: string | null}> {
    return this.http
      .get<Answer<P, 'get'>>(fill(path, (options as {path?: Record<string, unknown>}).path), {
        params: query((options as {query?: Record<string, unknown>}).query),
        headers: new HttpHeaders(options.headers ?? {}),
        observe: 'response',
      })
      .pipe(
        map((response: HttpResponse<Answer<P, 'get'>>) => {
          const position = response.headers.get('Baton-Journal-Position');
          return {
            body: response.body as Answer<P, 'get'>,
            etag: response.headers.get('ETag'),
            position: position && /^\d+$/.test(position) ? Number(position) : null,
            asOf: response.headers.get('Baton-As-Of'),
          };
        }),
        catchError((error: unknown) => throwError(() => toApiError(error))),
      );
  }

  private write<R>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, options: object): Observable<R> {
    const {idempotencyKey, ifMatch, headers, context, body} = options as {
      idempotencyKey?: string;
      ifMatch?: string | number;
      headers?: Record<string, string>;
      context?: HttpContext;
      body?: unknown;
    };
    let all = new HttpHeaders(headers ?? {}).set('Idempotency-Key', idempotencyKey ?? newIdempotencyKey());
    if (ifMatch !== undefined) all = all.set('If-Match', typeof ifMatch === 'number' ? `"${ifMatch}"` : ifMatch);
    return this.http
      .request<R>(method, fill(path, (options as {path?: Record<string, unknown>}).path), {
        body,
        headers: all,
        params: query((options as {query?: Record<string, unknown>}).query),
        context,
      })
      .pipe(catchError((error: unknown) => throwError(() => toApiError(error))));
  }
}

/** The ApiError of a failed resource, or null. */
export function errorOf(resource: {error: Signal<unknown>}): ApiError | null {
  const error = resource.error();
  return error ? toApiError(error) : null;
}
