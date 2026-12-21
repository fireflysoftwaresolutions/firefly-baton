import {HttpInterceptorFn, HttpResponse} from '@angular/common/http';
import {Injectable, inject, signal} from '@angular/core';
import {catchError, tap, throwError} from 'rxjs';
import {toApiError} from './api';

const MUTATING = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

/** baton answered a write with 503 `unavailable`: it is read-only until a write goes through again. */
@Injectable({providedIn: 'root'})
export class ReadOnlyState {
  readonly active = signal(false);
}

export const readOnlyInterceptor: HttpInterceptorFn = (request, next) => {
  if (!MUTATING.has(request.method)) return next(request);
  const state = inject(ReadOnlyState);
  return next(request).pipe(
    tap((event) => {
      if (event instanceof HttpResponse && event.ok) state.active.set(false);
    }),
    catchError((error: unknown) => {
      const failure = toApiError(error);
      if (failure.status === 503 && failure.problem?.type.endsWith('/unavailable')) state.active.set(true);
      return throwError(() => error);
    }),
  );
};
