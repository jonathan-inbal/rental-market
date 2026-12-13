#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdint.h>
#include <string.h>

/* Weighted, decreasing isotonic regression on each independent row. The
   multiply, merge and divide order matches listing_outcomes.decreasing_rates. */
typedef struct {
    double sum, weight;
    Py_ssize_t length;
} Block;

static int matrix(PyObject *obj, Py_buffer *view, int flags)
{
    if (PyObject_GetBuffer(obj, view, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT | flags) < 0)
        return -1;
    if (view->ndim != 2 || view->itemsize != sizeof(double) ||
        strcmp(view->format, "d") != 0 || (uintptr_t)view->buf % sizeof(double) != 0) {
        PyErr_SetString(PyExc_ValueError, "expected an aligned, contiguous binary64 matrix");
        return -1;
    }
    return 0;
}

static PyObject *pool_rows(PyObject *self, PyObject *args)
{
    PyObject *values_obj, *weights_obj;
    Py_buffer values = {0}, weights = {0};
    Block *blocks = NULL;
    if (!PyArg_ParseTuple(args, "OO:pool_rows", &values_obj, &weights_obj))
        return NULL;
    if (matrix(values_obj, &values, PyBUF_WRITABLE) < 0 || matrix(weights_obj, &weights, 0) < 0)
        goto done;
    const Py_ssize_t height = values.shape[0], width = values.shape[1];
    if (weights.shape[0] != height || weights.shape[1] != width) {
        PyErr_SetString(PyExc_ValueError, "rate and weight shapes must match");
        goto done;
    }
    if (height == 0 || width == 0)
        goto done;
    if ((size_t)width > SIZE_MAX / sizeof(Block) ||
        !(blocks = PyMem_Malloc((size_t)width * sizeof(Block)))) {
        PyErr_NoMemory();
        goto done;
    }
    double *rate = values.buf;
    const double *weight = weights.buf;
    for (Py_ssize_t row = 0; row < height; ++row, rate += width, weight += width) {
        Py_ssize_t n = 0, pos = 0;
        for (Py_ssize_t k = 0; k < width; ++k) {
            blocks[n++] = (Block){rate[k]*weight[k], weight[k], 1};
            while (n > 1) {
                Block *a = &blocks[n-2], *b = &blocks[n-1];
                if (!(a->sum/a->weight < b->sum/b->weight))
                    break;
                a->sum += b->sum;
                a->weight += b->weight;
                a->length += b->length;
                --n;
            }
        }
        for (Py_ssize_t k = 0; k < n; ++k) {
            double value = blocks[k].sum/blocks[k].weight;
            for (Py_ssize_t j = 0; j < blocks[k].length; ++j)
                rate[pos++] = value;
        }
    }
done:
    PyMem_Free(blocks);
    PyBuffer_Release(&weights);
    PyBuffer_Release(&values);
    if (PyErr_Occurred())
        return NULL;
    Py_RETURN_NONE;
}

static PyMethodDef methods[] = {
    {"pool_rows", pool_rows, METH_VARARGS, "Fit independent decreasing probability curves in place."},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "_pricing_accel", NULL, -1, methods};
PyMODINIT_FUNC PyInit__pricing_accel(void) { return PyModule_Create(&module); }
