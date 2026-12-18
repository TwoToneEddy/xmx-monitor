#!/usr/bin/env python3
"""GPU workload with known XMX use, for counter validation.

Runs an OpenCL kernel on the Intel GPU for a set time:
  int8  - intel_sub_group_i8_i8_matrix_mad_k32   (DPAS, INT8)  -> XMX
  fp16  - intel_sub_group_f16_f16_matrix_mad_k16 (DPAS, FP16)  -> XMX
  bf16  - intel_sub_group_bf16_bf16_matrix_mad_k16 (DPAS, BF16) -> XMX
  dp4a  - dot_acc_sat_4x8packed_ss_int (DP4A, packed INT8 dot product on the
          vector engines; XeSS's DP4a fallback path) -> expected no XMX
  alu   - same loop shape with ordinary integer multiply-adds -> no XMX (control)

The instruction path can be verified: set IGC_ShaderDumpEnable=1 and
IGC_DumpToCustomDir=<dir>, then grep the .asm files for "dpas".

Usage: tools/xmx-workload.py {int8|fp16|bf16|dp4a|alu} [SECONDS]
Stdlib only (ctypes against libOpenCL.so.1).
"""
import ctypes as C
import sys
import time

KERNELS = {
    "int8": """
__attribute__((intel_reqd_sub_group_size(16)))
__kernel void k(__global int *out, int iters) {
    int8 acc = (int8)(0);
    short8 a = (short8)(get_global_id(0) & 0x7f);
    int8 b = (int8)(0x01010101);
    for (int i = 0; i < iters; i++) {
        acc = intel_sub_group_i8_i8_matrix_mad_k32(a, b, acc);
        a = as_short8(as_char16(a) + (char16)(1));
    }
    out[get_global_id(0)] = acc.s0 + acc.s7;
}""",
    "fp16": """
__attribute__((intel_reqd_sub_group_size(16)))
__kernel void k(__global float *out, int iters) {
    float8 acc = (float8)(0.0f);
    short8 a = (short8)(0x3c00);  /* 1.0h */
    int8 b = (int8)(0x3c003c00);
    for (int i = 0; i < iters; i++) {
        acc = intel_sub_group_f16_f16_matrix_mad_k16(a, b, acc);
        a = a ^ (short8)(i & 1);
    }
    out[get_global_id(0)] = acc.s0 + acc.s7;
}""",
    "bf16": """
__attribute__((intel_reqd_sub_group_size(16)))
__kernel void k(__global float *out, int iters) {
    float8 acc = (float8)(0.0f);
    short8 a = (short8)(0x3f80);  /* 1.0bf */
    int8 b = (int8)(0x3f803f80);
    for (int i = 0; i < iters; i++) {
        acc = intel_sub_group_bf16_bf16_matrix_mad_k16(a, b, acc);
        a = a ^ (short8)(i & 1);
    }
    out[get_global_id(0)] = acc.s0 + acc.s7;
}""",
    "dp4a": """
#pragma OPENCL EXTENSION cl_khr_integer_dot_product : enable
__attribute__((intel_reqd_sub_group_size(16)))
__kernel void k(__global int *out, int iters) {
    int8 acc = (int8)(0);
    uint8 a = (uint8)(get_global_id(0) * 0x01030507u);
    uint8 b = (uint8)(0x01010101u);
    for (int i = 0; i < iters; i++) {
        acc.s0 = dot_acc_sat_4x8packed_ss_int(a.s0, b.s0, acc.s0);
        acc.s1 = dot_acc_sat_4x8packed_ss_int(a.s1, b.s1, acc.s1);
        acc.s2 = dot_acc_sat_4x8packed_ss_int(a.s2, b.s2, acc.s2);
        acc.s3 = dot_acc_sat_4x8packed_ss_int(a.s3, b.s3, acc.s3);
        acc.s4 = dot_acc_sat_4x8packed_ss_int(a.s4, b.s4, acc.s4);
        acc.s5 = dot_acc_sat_4x8packed_ss_int(a.s5, b.s5, acc.s5);
        acc.s6 = dot_acc_sat_4x8packed_ss_int(a.s6, b.s6, acc.s6);
        acc.s7 = dot_acc_sat_4x8packed_ss_int(a.s7, b.s7, acc.s7);
        a = rotate(a, (uint8)(3)) + b;
    }
    out[get_global_id(0)] = acc.s0 + acc.s7;
}""",
    "alu": """
__attribute__((intel_reqd_sub_group_size(16)))
__kernel void k(__global int *out, int iters) {
    int8 acc = (int8)(0);
    int8 a = (int8)(get_global_id(0));
    int8 b = (int8)(0x01010101);
    for (int i = 0; i < iters; i++) {
        acc = acc * (int8)(1103515245) + (a ^ (acc >> 7));
        a = rotate(a, (int8)(1)) + b;
    }
    out[get_global_id(0)] = acc.s0 + acc.s7;
}""",
}

GLOBAL = 16 * 1024
ITERS = 20000

cl = C.CDLL("libOpenCL.so.1")
for fn in ("clCreateContext", "clCreateCommandQueue", "clCreateProgramWithSource",
           "clCreateKernel", "clCreateBuffer"):
    getattr(cl, fn).restype = C.c_void_p


def check(err, what):
    if err != 0:
        raise SystemExit(f"{what} failed: CL error {err}")


def intel_device():
    n = C.c_uint()
    check(cl.clGetPlatformIDs(0, None, C.byref(n)), "clGetPlatformIDs")
    plats = (C.c_void_p * n.value)()
    cl.clGetPlatformIDs(n, plats, None)
    for p in plats:
        name = C.create_string_buffer(256)
        cl.clGetPlatformInfo(C.c_void_p(p), 0x0902, 256, name, None)  # CL_PLATFORM_NAME
        if b"Intel" in name.value:
            dev = C.c_void_p()
            check(cl.clGetDeviceIDs(C.c_void_p(p), 1 << 2, 1, C.byref(dev), None), "clGetDeviceIDs")  # GPU
            return dev
    raise SystemExit("no Intel OpenCL platform")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode not in KERNELS:
        raise SystemExit(__doc__)
    secs = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
    dev = intel_device()
    err = C.c_int()
    ctx = C.c_void_p(cl.clCreateContext(None, 1, C.byref(dev), None, None, C.byref(err)))
    check(err.value, "clCreateContext")
    q = C.c_void_p(cl.clCreateCommandQueue(ctx, dev, 0, C.byref(err)))
    check(err.value, "clCreateCommandQueue")
    src = C.c_char_p(KERNELS[mode].encode())
    prog = C.c_void_p(cl.clCreateProgramWithSource(ctx, 1, C.byref(src), None, C.byref(err)))
    check(err.value, "clCreateProgramWithSource")
    if cl.clBuildProgram(prog, 1, C.byref(dev), b"-cl-std=CL2.0", None, None) != 0:
        log = C.create_string_buffer(65536)
        cl.clGetProgramBuildInfo(prog, dev, 0x1183, 65536, log, None)  # BUILD_LOG
        raise SystemExit("build failed:\n" + log.value.decode(errors="replace"))
    kern = C.c_void_p(cl.clCreateKernel(prog, b"k", C.byref(err)))
    check(err.value, "clCreateKernel")
    buf = C.c_void_p(cl.clCreateBuffer(ctx, 1, GLOBAL * 4, None, C.byref(err)))  # READ_WRITE
    check(err.value, "clCreateBuffer")
    iters = C.c_int(ITERS)
    cl.clSetKernelArg(kern, 0, C.sizeof(C.c_void_p), C.byref(buf))
    cl.clSetKernelArg(kern, 1, C.sizeof(iters), C.byref(iters))
    gsz, lsz = C.c_size_t(GLOBAL), C.c_size_t(64)
    t0 = time.monotonic()
    n = 0
    print(f"{time.strftime('%H:%M:%S')} start {mode}", flush=True)
    while time.monotonic() - t0 < secs:
        check(cl.clEnqueueNDRangeKernel(q, kern, 1, None, C.byref(gsz), C.byref(lsz), 0, None, None), "enqueue")
        check(cl.clFinish(q), "clFinish")
        n += 1
    dt = time.monotonic() - t0
    print(f"{time.strftime('%H:%M:%S')} stop {mode}: {n} dispatches in {dt:.2f}s "
          f"({n * GLOBAL // 16 * ITERS} subgroup matrix ops)", flush=True)


if __name__ == "__main__":
    main()
