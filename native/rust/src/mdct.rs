//! Stereo MDCT for the Windows player. The C codec owns the window/history.
//! A null callback selects its original SSE (or scalar) transform.
use std::{f64::consts::PI, sync::OnceLock};

pub type Transform = unsafe extern "C" fn(*const f32, *const f32, *mut f32, *mut f32, i32);
#[cfg(not(feature = "fft-mdct"))]
fn available(prefer: bool, supported: bool, probe: impl FnOnce() -> bool) -> bool {
    prefer && supported && probe()
}

#[cfg(not(feature = "fft-mdct"))]
fn checked() -> bool {
    static CHECK: OnceLock<bool> = OnceLock::new();
    *CHECK.get_or_init(|| {
        #[cfg(test)]
        {
            crate::codec::probe_avx2().is_ok()
        }
        #[cfg(not(test))]
        {
            use std::{
                process::Command,
                time::{Duration, Instant},
            };
            let Ok(exe) = std::env::current_exe() else {
                return false;
            };
            let Ok(mut child) = Command::new(exe).arg("--probe-avx2").spawn() else {
                return false;
            };
            let start = Instant::now();
            loop {
                match child.try_wait() {
                    Ok(Some(status)) => return status.success(),
                    Ok(None) if start.elapsed() < Duration::from_secs(5) => {
                        std::thread::sleep(Duration::from_millis(10))
                    }
                    _ => {
                        let _ = child.kill();
                        let _ = child.wait();
                        return false;
                    }
                }
            }
        }
    })
}

pub fn select(n: usize, prefer: bool) -> Option<Transform> {
    if !matches!(n, 480 | 960) {
        return None;
    }
    #[cfg(feature = "fft-mdct")]
    {
        let _ = prefer;
        fft::plan(n);
        Some(fft::transform)
    }
    #[cfg(not(feature = "fft-mdct"))]
    {
        if available(prefer, is_x86_feature_detected!("avx2"), checked) {
            exact(n)
        } else {
            None
        }
    }
}

#[cfg(any(test, not(feature = "fft-mdct")))]
pub fn exact(n: usize) -> Option<Transform> {
    #[cfg(target_arch = "x86_64")]
    if is_x86_feature_detected!("avx2") {
        avx::table(n);
        return Some(avx::transform);
    }
    None
}

#[cfg(all(target_arch = "x86_64", any(test, not(feature = "fft-mdct"))))]
mod avx {
    use super::*;
    use std::arch::x86_64::*;

    #[repr(align(32))]
    #[derive(Clone, Copy)]
    pub(super) struct Row([f32; 8]);

    // Consecutive 8-frequency tiles, sample-major inside a tile. Both channels
    // consume each cache line together. Only allocate tables for rates in use.
    pub(super) fn table(n: usize) -> &'static [Row] {
        static LOW: OnceLock<Vec<Row>> = OnceLock::new();
        static HIGH: OnceLock<Vec<Row>> = OnceLock::new();
        let slot = if n == 480 { &LOW } else { &HIGH };
        slot.get_or_init(|| {
            let mut rows = vec![Row([0.; 8]); n / 8 * 2 * n];
            let factor = PI / n as f64;
            for (k, block) in rows.chunks_exact_mut(2 * n).enumerate() {
                for j in 0..8 {
                    let omega = ((8 * k + j) as f64 + 0.5) * factor;
                    for (i, row) in block.iter_mut().enumerate() {
                        row.0[j] = ((i as f64 + 0.5 + (n / 2) as f64) * omega).cos() as f32;
                    }
                }
            }
            rows
        })
    }

    // SAFETY: selected only after OS/CPU feature detection. The C caller
    // supplies 2*n readable samples and n writable bins per channel.
    #[target_feature(enable = "avx2")]
    pub(super) unsafe extern "C" fn transform(
        l: *const f32,
        r: *const f32,
        lo: *mut f32,
        ro: *mut f32,
        size: i32,
    ) {
        let n = size as usize;
        let scale = _mm256_set1_ps(2. / n as f32);
        unsafe {
            for (k, block) in table(n).chunks_exact(2 * n).enumerate() {
                let mut a = [_mm256_setzero_ps(); 4];
                let mut b = a;
                for (i, rows) in block.as_chunks::<4>().0.iter().enumerate() {
                    for j in 0..4 {
                        let c = _mm256_load_ps(rows[j].0.as_ptr());
                        let x = _mm256_set1_ps(*l.add(4 * i + j));
                        let y = _mm256_set1_ps(*r.add(4 * i + j));
                        a[j] = _mm256_add_ps(a[j], _mm256_mul_ps(x, c));
                        b[j] = _mm256_add_ps(b[j], _mm256_mul_ps(y, c));
                    }
                }
                // Preserve the original four accumulators and final rounding order.
                for (out, v) in [(lo, a), (ro, b)] {
                    let s = _mm256_add_ps(_mm256_add_ps(v[0], v[2]), _mm256_add_ps(v[1], v[3]));
                    _mm256_storeu_ps(out.add(8 * k), _mm256_mul_ps(s, scale));
                }
            }
        }
    }
}

#[cfg(any(test, feature = "fft-mdct"))]
pub mod fft {
    use super::*;
    #[derive(Clone, Copy, Default)]
    struct Complex(f64, f64);
    impl Complex {
        fn phase(a: f64) -> Self {
            let (s, c) = a.sin_cos();
            Self(c, s)
        }
        fn mul(self, b: Self) -> Self {
            Self(self.0 * b.0 - self.1 * b.1, self.0 * b.1 + self.1 * b.0)
        }
        fn add(self, b: Self) -> Self {
            Self(self.0 + b.0, self.1 + b.1)
        }
        fn sub(self, b: Self) -> Self {
            Self(self.0 - b.0, self.1 - b.1)
        }
    }
    pub(super) struct Plan {
        roots: Vec<Complex>,
        rotate: Vec<Complex>,
    }
    pub(super) fn plan(n: usize) -> &'static Plan {
        static LOW: OnceLock<Plan> = OnceLock::new();
        static HIGH: OnceLock<Plan> = OnceLock::new();
        let slot = if n == 480 { &LOW } else { &HIGH };
        let m = n / 2;
        slot.get_or_init(|| Plan {
            roots: (0..m)
                .map(|i| Complex::phase(-2. * PI * i as f64 / m as f64))
                .collect(),
            rotate: (0..m)
                .map(|i| Complex::phase(-PI * (i as f64 + 0.125) / n as f64))
                .collect(),
        })
    }

    impl Plan {
        // Decimation in time. 240 and 480 factor entirely into 2, 3 and 5.
        // Each child reads a strided subsequence and writes a disjoint output block.
        fn fft(&self, input: &[Complex], out: &mut [Complex], stride: usize) {
            let n = out.len();
            if n == 1 {
                out[0] = input[0];
                return;
            }
            let radix = if n.is_multiple_of(2) {
                2
            } else if n.is_multiple_of(3) {
                3
            } else {
                5
            };
            let width = n / radix;
            for (j, part) in out.chunks_exact_mut(width).enumerate() {
                self.fft(&input[j * stride..], part, stride * radix);
            }
            if radix == 2 {
                let (left, right) = out.split_at_mut(width);
                for i in 0..width {
                    let a = left[i];
                    let b = right[i].mul(self.roots[i * stride]);
                    left[i] = a.add(b);
                    right[i] = a.sub(b);
                }
            } else {
                for i in 0..width {
                    let mut temp = [Complex::default(); 5];
                    for j in 0..radix {
                        temp[j] = out[i + j * width]
                    }
                    for j in 0..radix {
                        let k = i + j * width;
                        let mut sum = temp[0];
                        for (t, v) in temp.iter().enumerate().take(radix).skip(1) {
                            sum = sum.add(v.mul(self.roots[(k * t % n) * stride]));
                        }
                        out[k] = sum;
                    }
                }
            }
        }
        fn apply(&self, x: &[f32], out: &mut [f32], work: &mut Workspace) {
            let n = out.len();
            let m = n / 2;
            // Fold the 2N window onto an N-point DCT-IV. Pair each even input
            // with its mirrored odd input, then rotate before and after the N/2 FFT.
            let fold = |i: usize| {
                let a = -(x[3 * m - 1 - i] as f64);
                if i < m {
                    a - x[3 * m + i] as f64
                } else {
                    a + x[i - m] as f64
                }
            };
            for j in 0..m {
                work.input[j] = Complex(fold(2 * j), fold(n - 1 - 2 * j)).mul(self.rotate[j]);
            }
            self.fft(&work.input[..m], &mut work.output[..m], 1);
            for j in 0..m {
                let z = work.output[j].mul(self.rotate[j]);
                out[2 * j] = (z.0 * 2. / n as f64) as f32;
                out[n - 1 - 2 * j] = (-z.1 * 2. / n as f64) as f32;
            }
        }
    }
    struct Workspace {
        input: [Complex; 480],
        output: [Complex; 480],
    }
    thread_local! {
        static WORK: std::cell::RefCell<Workspace> = const {
            std::cell::RefCell::new(Workspace {
                input: [Complex(0., 0.); 480],
                output: [Complex(0., 0.); 480],
            })
        };
    }
    pub(crate) unsafe extern "C" fn transform(
        l: *const f32,
        r: *const f32,
        lo: *mut f32,
        ro: *mut f32,
        size: i32,
    ) {
        let n = size as usize;
        let p = plan(n);
        WORK.with_borrow_mut(|work| {
            for (input, output) in [(l, lo), (r, ro)] {
                // Same input/output contract as the exact stereo callback.
                unsafe {
                    p.apply(
                        std::slice::from_raw_parts(input, 2 * n),
                        std::slice::from_raw_parts_mut(output, n),
                        work,
                    )
                }
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(not(feature = "fft-mdct"))]
    #[test]
    fn fallback_without_avx2() {
        assert!(!available(true, false, || panic!(
            "unsupported CPU must skip probe"
        )));
        assert!(!available(false, true, || panic!(
            "disabled acceleration must skip probe"
        )));
        assert!(!available(true, true, || false));
        let mut enc = crate::codec::Encoder::configured(96000, false).unwrap();
        assert_eq!(enc.name(), "SSE");
        assert_eq!(enc.encode(&[0; 5760], 960).unwrap().len(), 1200);
    }
    #[test]
    fn fft_vs_direct() {
        for n in [480usize, 960] {
            let mut x = vec![0f32; 2 * n];
            x[n - 1] = 1.;
            let y: Vec<_> = (0..2 * n)
                .map(|i| ((i as f32 * 0.71).sin() + ((i * i % 77) as f32 - 38.) / 41.) * 0.4)
                .collect();
            let mut a = vec![0.; n];
            let mut b = vec![0.; n];
            unsafe {
                fft::transform(
                    x.as_ptr(),
                    y.as_ptr(),
                    a.as_mut_ptr(),
                    b.as_mut_ptr(),
                    n as i32,
                )
            }
            for (input, output) in [(&x, a), (&y, b)] {
                let mut worst = 0f64;
                for (k, z) in output.iter().enumerate() {
                    let angle = (k as f64 + 0.5) * PI / n as f64;
                    let reference = input
                        .iter()
                        .enumerate()
                        .map(|(i, &sample)| {
                            sample as f64 * ((i as f64 + 0.5 + n as f64 / 2.) * angle).cos()
                        })
                        .sum::<f64>()
                        * 2.
                        / n as f64;
                    worst = worst.max((*z as f64 - reference).abs());
                }
                println!("N={n} FFT max absolute error {worst:e}");
                assert!(worst < 1e-7);
            }
        }
    }
}
