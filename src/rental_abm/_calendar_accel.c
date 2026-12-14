#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdint.h>
#include <string.h>
#include <math.h>

/* One chronological buffer per state, including the zero terminal padding. */
static int double_buffer(PyObject *obj, Py_buffer *view, int flags)
{
    if (PyObject_GetBuffer(obj, view, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT | flags) < 0)
        return -1;
    if (view->ndim != 1 || strcmp(view->format, "d") != 0 ||
        view->itemsize != sizeof(double) || (uintptr_t)view->buf % sizeof(double) != 0) {
        PyErr_SetString(PyExc_ValueError, "lease calendar requires aligned contiguous double arrays");
        return -1;
    }
    return 0;
}

static PyObject *fill_period(PyObject *self, PyObject *args)
{
    PyObject *pay_object, *extra_object, *vacant_object, *successor_object;
    Py_buffer pay = {0}, extra = {0}, vacant = {0}, successor = {0};
    Py_ssize_t start, end, term;
    double v, expiry_discount, retention, rent, match, reserved;
    if (!PyArg_ParseTuple(args, "OOOOnnndddddd:fill_cap_period",
                          &pay_object, &extra_object, &vacant_object, &successor_object, &start, &end, &term,
                          &v, &expiry_discount, &retention, &rent, &match, &reserved))
        return NULL;
    if (double_buffer(pay_object, &pay, 0) < 0 ||
        double_buffer(extra_object, &extra, PyBUF_WRITABLE) < 0 ||
        double_buffer(vacant_object, &vacant, PyBUF_WRITABLE) < 0 ||
        double_buffer(successor_object, &successor, 0) < 0)
        goto done;
    if (start < 0 || end < start || term < 1 || end >= pay.shape[0] || end >= successor.shape[0] ||
        end >= extra.shape[0] || term >= extra.shape[0]-end ||
        end >= vacant.shape[0] || term >= vacant.shape[0]-end) {
        PyErr_SetString(PyExc_ValueError, "lease calendar period exceeds its buffers");
        goto done;
    }
    const double *paying = pay.buf;
    const double *signed_continuation = successor.buf;
    double *continuation = extra.buf, *waiting = vacant.buf;
    const double release = (1.-retention)*v, fail = (1.-match)*v;
    const double immediate = 1.-reserved, delayed = reserved*v;
    /* Same operation order as the portable recurrence. A reservation starts
       paying one month later. An expiry can renew or return to vacancy. */
    for (Py_ssize_t t = end; t-- > start;) {
        Py_ssize_t expiry = t+term;
        continuation[t] = expiry_discount*(retention*continuation[expiry] + release*waiting[expiry+1]);
        double now = rent*paying[t] + signed_continuation[t];
        double following = rent*paying[t+1] + signed_continuation[t+1];
        waiting[t] = fail*waiting[t+1] + match*(immediate*now + delayed*following);
    }
done:
    PyBuffer_Release(&successor);
    PyBuffer_Release(&vacant);
    PyBuffer_Release(&extra);
    PyBuffer_Release(&pay);
    if (PyErr_Occurred())
        return NULL;
    Py_RETURN_NONE;
}

/* Discount the four monthly withdrawal exposures in chronological storage.
   Use the same addition followed by multiplication as the NumPy fallback. */
static PyObject *discount_bills(PyObject *self, PyObject *args)
{
    PyObject *bills_object, *out_object;
    Py_buffer bills = {0}, out = {0};
    double v;
    if (!PyArg_ParseTuple(args, "OOd:discount_bills", &bills_object, &out_object, &v))
        return NULL;
    int flags = PyBUF_C_CONTIGUOUS | PyBUF_FORMAT;
    if (PyObject_GetBuffer(bills_object, &bills, flags) < 0)
        return NULL;
    if (PyObject_GetBuffer(out_object, &out, flags | PyBUF_WRITABLE) < 0)
        goto done;
    if (bills.ndim != 2 || out.ndim != 2 ||
        bills.shape[1] != 4 || out.shape[1] != 4 || out.shape[0]-1 != bills.shape[0] ||
        strcmp(bills.format, "d") != 0 || strcmp(out.format, "d") != 0 ||
        bills.itemsize != sizeof(double) || out.itemsize != sizeof(double) ||
        (uintptr_t)bills.buf % sizeof(double) || (uintptr_t)out.buf % sizeof(double)) {
        PyErr_SetString(PyExc_ValueError, "expected n by 4 bills and (n+1) by 4 discounted doubles");
        goto done;
    }
    const double *cost = bills.buf;
    double *pv = out.buf;
    for (Py_ssize_t t = bills.shape[0]; t-- > 0;) {
        for (int j = 0; j < 4; ++j) {
            Py_ssize_t k = 4*t+j;
            pv[k] = v * (cost[k] + pv[k+4]);
        }
    }
done:
    PyBuffer_Release(&out);
    PyBuffer_Release(&bills);
    if (PyErr_Occurred())
        return NULL;
    Py_RETURN_NONE;
}

/* The final axis holds receipts, withdrawn months, indexed withdrawn months,
   fixed upkeep while withdrawn, and operating bills avoided by withdrawal. */
static PyObject *fill_spell_period(PyObject *self, PyObject *args)
{
    PyObject *objects[6];
    Py_buffer a[6] = {{0}};
    const int dims[] = {1, 2, 3, 3, 4, 4};
    Py_ssize_t start, end, term;
    double v, retention, reserved;
    if (!PyArg_ParseTuple(args, "OOOOOOnnnddd", &objects[0], &objects[1], &objects[2], &objects[3],
                          &objects[4], &objects[5], &start, &end, &term, &v, &retention, &reserved))
        return NULL;
    for (int i=0; i<6; i++) {
        int flags = PyBUF_C_CONTIGUOUS | PyBUF_FORMAT;
        if (i>=2 && i<=4) flags |= PyBUF_WRITABLE;
        if (PyObject_GetBuffer(objects[i], &a[i], flags)<0) goto done;
        if (a[i].ndim!=dims[i] || strcmp(a[i].format,"d")!=0 ||
            a[i].itemsize!=sizeof(double) || (uintptr_t)a[i].buf % sizeof(double)!=0) goto invalid;
    }
    Py_ssize_t origins=a[5].shape[0], ages=a[5].shape[1], caps=a[5].shape[2], n=a[0].shape[0]-1;
    if (start<0 || end<start || end>n || term<1 || origins<1 || ages<1 || caps<1 ||
        a[1].shape[0]<=n || a[1].shape[1]!=4 || a[2].shape[0]<=end || term>=a[2].shape[0]-end ||
        a[2].shape[1]!=caps || a[2].shape[2]!=5 || memcmp(a[2].shape,a[3].shape,3*sizeof(Py_ssize_t))!=0 ||
        a[4].shape[0]<origins || a[4].shape[1]!=ages || a[4].shape[2]!=caps ||
        a[4].shape[3]!=5 || a[5].shape[3]!=4) goto invalid;
    const double *pay=a[0].buf, *outside=a[1].buf, *terms=a[5].buf;
    double *future=a[2].buf, *opening=a[3].buf, *waiting=a[4].buf;
    for (Py_ssize_t k=3; k<a[5].len/(Py_ssize_t)sizeof(double); k+=4)
        if (!(terms[k]>=0. && terms[k]<(double)caps && terms[k]==floor(terms[k]))) goto invalid;
    const double renew=pow(v,(double)term), release=(1.-retention)*v;
    Py_BEGIN_ALLOW_THREADS
    for (Py_ssize_t t=end; t-- > start;) {
        for (Py_ssize_t k=0; k<caps*5; k++)
            future[t*caps*5+k] = renew*(retention*future[(t+term)*caps*5+k]+release*opening[(t+term+1)*caps*5+k]);
        /* A successor cannot enter vacancy until a full term and one
           release month have elapsed. Only future cash is needed earlier. */
        if (t <= term) continue;
        for (Py_ssize_t o=0; o<origins; o++) {
            /* Before the condition changed, an older listing could have
               opened at the latest in month start-1. A new listing can
               open no earlier than both start and the first turnover.
               Values after the last scheduled change use the final age. */
            Py_ssize_t earliest = 0, stop = t-term;
            if (o+1 < origins) {
                earliest = t-start+1;
                if (earliest >= ages) earliest = ages-1;
            } else if (t-start+1 < stop) {
                stop = t-start+1;
            }
            if (stop > ages) stop = ages;
            for (Py_ssize_t age=earliest; age<stop; age++) {
                for (Py_ssize_t cap=0; cap<caps; cap++) {
                    Py_ssize_t ix=(o*ages+age)*caps+cap;
                    const double *offer=terms+4*ix;
                    double *row=waiting+5*ix;
                    if (offer[2]) {
                        row[0]=0.;
                        memcpy(row+1, outside+4*t, 4*sizeof(double));
                        continue;
                    }
                    Py_ssize_t target=(Py_ssize_t)offer[3];
                    const double *now=future+5*(t*caps+target), *later=now+5*caps;
                    /* Ascending ages leave the next age's previous-month value available. */
                    const double *failed = age+1<ages ? row+5*caps : row;
                    const double mass=offer[1], fail=(1.-mass)*v;
                    for (int k=0; k<5; k++) {
                        double signed_value=(1.-reserved)*now[k]+reserved*v*later[k];
                        if (!k) signed_value+=offer[0]*((1.-reserved)*pay[t]+reserved*v*pay[t+1]);
                        row[k]=mass*signed_value+fail*failed[k];
                    }
                }
            }
        }
        memcpy(opening+5*t*caps, waiting+5*(origins-1)*ages*caps, 5*caps*sizeof(double));
    }
    Py_END_ALLOW_THREADS
    goto done;
invalid:
    PyErr_SetString(PyExc_ValueError, "invalid successor spell buffers or inherited cap index");
done:
    for (int i=5; i>=0; i--) PyBuffer_Release(&a[i]);
    if (PyErr_Occurred()) return NULL;
    Py_RETURN_NONE;
}

static PyMethodDef methods[] = {
    {"discount_bills", discount_bills, METH_VARARGS, "Discount monthly withdrawal exposures."},
    {"fill_cap_period", fill_period, METH_VARARGS, "Value one lease calendar period at its inherited rent cap."},
    {"fill_spell_period", fill_spell_period, METH_VARARGS, "Value vacancy-age and tenure transitions during a condition period."},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "_calendar_accel", NULL, -1, methods};
PyMODINIT_FUNC PyInit__calendar_accel(void) { return PyModule_Create(&module); }
