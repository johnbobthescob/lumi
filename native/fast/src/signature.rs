//! The decision thresholds are calibrated for Pillow L + bilinear. Match its
//! fixed-point weights and round after each pass, including at cropped edges.
const ONE: u32 = 1 << 22;

struct Kernel {
    start: usize,
    weights: Vec<u32>,
}

fn kernels(src: usize, dst: usize) -> Vec<Kernel> {
    let scale = src as f64 / dst as f64;
    let support = scale.max(1.0);
    (0..dst)
        .map(|i| {
            let center = (i as f64 + 0.5) * scale;
            let start = (center - support + 0.5) as usize;
            let end = ((center + support + 0.5) as usize).min(src);
            let triangle = |x: usize| (1.0 - ((x as f64 + 0.5 - center) / support).abs()).max(0.0);
            let sum: f64 = (start..end).map(triangle).sum();
            let weights = (start..end)
                .map(|x| (triangle(x) / sum * ONE as f64).round() as u32)
                .collect();
            Kernel { start, weights }
        })
        .collect()
}

fn gray(row: &[u8], out: &mut [u8]) {
    for (pixel, l) in row.chunks_exact(4).zip(out) {
        let [r, g, b, _] = [pixel[0] as u32, pixel[1] as u32, pixel[2] as u32, 0];
        *l = ((19595 * r + 38470 * g + 7471 * b + 32768) >> 16) as u8;
    }
}

/// Horizontal pass first for the landscape reductions accepted by lumi_signature.
pub fn signature(src: &[u8], w: usize, h: usize, width: usize, height: usize) -> Vec<u8> {
    let horizontal = kernels(w, width);
    let mut tmp = vec![0; width * h];
    let mut row = vec![0; w];
    for (input, result) in src.chunks_exact(w * 4).zip(tmp.chunks_exact_mut(width)) {
        gray(input, &mut row);
        for (dst, k) in result.iter_mut().zip(&horizontal) {
            let values = &row[k.start..k.start + k.weights.len()];
            let sum = values
                .iter()
                .zip(&k.weights)
                .fold(ONE / 2, |s, (&v, &a)| s + v as u32 * a);
            *dst = (sum >> 22).min(255) as u8;
        }
    }
    let mut out = vec![0; width * height];
    let mut sums = vec![0u32; width];
    for (dst, k) in out.chunks_exact_mut(width).zip(kernels(h, height)) {
        sums.fill(ONE / 2);
        for (input, a) in tmp[k.start * width..].chunks_exact(width).zip(k.weights) {
            for (sum, &v) in sums.iter_mut().zip(input) {
                *sum += v as u32 * a;
            }
        }
        for (d, &sum) in dst.iter_mut().zip(&sums) {
            *d = (sum >> 22).min(255) as u8;
        }
    }
    out
}
