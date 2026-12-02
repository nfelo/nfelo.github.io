/* Small SuiteSparse interface. Input arrays belong to SciPy/NumPy. */
#include <cholmod.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    cholmod_common common;
    cholmod_factor *factor;
    size_t size;
} EloFactor;

static cholmod_sparse matrix_view(int size, int *p, int *i, double *x) {
    cholmod_sparse matrix = {0};
    matrix.nrow = size;
    matrix.ncol = size;
    matrix.nzmax = p[size];
    matrix.p = p;
    matrix.i = i;
    matrix.x = x;
    matrix.stype = -1;
    matrix.itype = CHOLMOD_INT;
    matrix.xtype = CHOLMOD_REAL;
    matrix.dtype = CHOLMOD_DOUBLE;
    matrix.sorted = 1;
    matrix.packed = 1;
    return matrix;
}

void *elo_analyze(int size, int *p, int *i, double *x, double *stats) {
    EloFactor *handle = calloc(1, sizeof(*handle));
    if (!handle) return NULL;
    cholmod_start(&handle->common);
    handle->size = (size_t)size;
    handle->common.nmethods = 2;
    handle->common.method[1].ordering = CHOLMOD_METIS;
    handle->common.method[0].ordering = CHOLMOD_AMD;
    handle->common.print = 0;
    handle->common.quick_return_if_not_posdef = 1;
    cholmod_sparse matrix = matrix_view(size, p, i, x);
    handle->factor = cholmod_analyze(&matrix, &handle->common);
    stats[0] = handle->common.lnz;
    stats[1] = handle->common.fl;
    if (!handle->factor) {
        cholmod_finish(&handle->common);
        free(handle);
        return NULL;
    }
    return handle;
}

int elo_factor(void *raw, int *p, int *i, double *x) {
    EloFactor *handle = raw;
    cholmod_sparse matrix = matrix_view((int)handle->size, p, i, x);
    int ok = cholmod_factorize(&matrix, handle->factor, &handle->common);
    return ok && handle->common.status == CHOLMOD_OK && handle->factor->minor == handle->size;
}

int elo_solve(void *raw, int cols, double *rhs, double *output) {
    EloFactor *handle = raw;
    cholmod_dense input = {0};
    input.nrow = handle->size;
    input.ncol = (size_t)cols;
    input.d = handle->size;
    input.nzmax = handle->size * (size_t)cols;
    input.x = rhs;
    input.xtype = CHOLMOD_REAL;
    input.dtype = CHOLMOD_DOUBLE;
    cholmod_dense *solution = cholmod_solve(CHOLMOD_A, handle->factor, &input, &handle->common);
    if (!solution) return 0;
    for (int col = 0; col < cols; col++)
        memcpy(output + col * input.d, (double*)solution->x + col * solution->d,
               handle->size * sizeof(double));
    cholmod_free_dense(&solution, &handle->common);
    return 1;
}

void elo_free(void *raw) {
    EloFactor *handle = raw;
    if (!handle) return;
    cholmod_free_factor(&handle->factor, &handle->common);
    cholmod_finish(&handle->common);
    free(handle);
}
