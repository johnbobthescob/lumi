//! C ABI for lumi.fast. No shared or retained frame state. Input buffers
//! must be readable and immutable for the duration of a call. A returned
//! Buffer (null ptr = failure) must be passed once to lumi_free.
//!
//! JPEG encoding is deliberately absent: measured on this CPU, Pillow's
//! libjpeg-turbo encodes a 1440x810 frame in ~3.5 ms and a pure-Rust encoder
//! took ~11 ms, so the crate does not carry one.
mod capture;
mod signature;

use capture::Source;
use fast_image_resize::{
    images::{Image, ImageRef},
    FilterType, PixelType, ResizeAlg, ResizeOptions, Resizer,
};
use std::panic::catch_unwind;
use std::ptr::{null_mut, slice_from_raw_parts_mut};
use std::slice::from_raw_parts;
use windows_sys::Win32::Foundation::HWND;

/// Bump when any signature or output format below changes. fast.py refuses a
/// library with a different value, so a stale copy can never be called wrongly.
const ABI: u32 = 3;

#[repr(C)]
pub struct Buffer {
    ptr: *mut u8,
    len: usize,
}

fn output(f: impl FnOnce() -> Option<Vec<u8>> + std::panic::UnwindSafe) -> Buffer {
    catch_unwind(|| {
        let bytes = f()?.into_boxed_slice();
        if bytes.is_empty() {
            return None;
        }
        let len = bytes.len();
        Some(Buffer {
            ptr: Box::into_raw(bytes).cast(),
            len,
        })
    })
    .ok()
    .flatten()
    .unwrap_or(Buffer {
        ptr: null_mut(),
        len: 0,
    })
}

#[no_mangle]
pub extern "C" fn lumi_abi() -> u32 {
    ABI
}

/// # Safety
/// Pass an unmodified returned Buffer once, after finishing all reads.
#[no_mangle]
pub unsafe extern "C" fn lumi_free(buf: Buffer) {
    if !buf.ptr.is_null() {
        drop(Box::from_raw(slice_from_raw_parts_mut(buf.ptr, buf.len)));
    }
}

fn pixels(w: u32, h: u32) -> Option<usize> {
    if w == 0 || h == 0 || w.max(h) > 32768 || w as u64 * h as u64 > 32_000_000 {
        None
    } else {
        Some(w as usize * h as usize)
    }
}

/// Four-byte pixels to packed RGB. `swap` reads BGRX (GDI), otherwise RGBX.
fn pack(src: &[u8], swap: bool) -> Vec<u8> {
    let count = src.len() / 4;
    let mut out = vec![0u8; count * 3];
    // One unaligned 4-byte store per pixel; each overlaps the next pixel's
    // first byte, which the next store overwrites. The last pixel is stored
    // as three bytes so nothing is written past the end.
    for (i, p) in src
        .chunks_exact(4)
        .enumerate()
        .take(count.saturating_sub(1))
    {
        let v = u32::from_le_bytes([p[0], p[1], p[2], p[3]]);
        let v = if swap { v.swap_bytes() >> 8 } else { v };
        // SAFETY: i < count - 1, so bytes 3i..3i+4 lie inside the 3*count buffer.
        unsafe {
            out.as_mut_ptr()
                .add(i * 3)
                .cast::<u32>()
                .write_unaligned(v.to_le())
        };
    }
    if let Some(p) = src.chunks_exact(4).last() {
        let o = &mut out[(count - 1) * 3..];
        if swap {
            o.copy_from_slice(&[p[2], p[1], p[0]]);
        } else {
            o.copy_from_slice(&p[..3]);
        }
    }
    out
}

/// Bilinear (Pillow-style antialiased) downscale to packed RGB. Never upscales.
fn rgb(src: &[u8], w: u32, h: u32, dw: u32, dh: u32, swap: bool) -> Option<Vec<u8>> {
    pixels(w, h)?;
    pixels(dw, dh)?;
    if dw > w || dh > h || src.len() != w as usize * h as usize * 4 {
        return None;
    }
    if (w, h) == (dw, dh) {
        return Some(pack(src, swap));
    }
    let image = ImageRef::new(w, h, src, PixelType::U8x4).ok()?;
    let mut out = Image::new(dw, dh, PixelType::U8x4);
    let options = ResizeOptions::new()
        .resize_alg(ResizeAlg::Convolution(FilterType::Bilinear))
        .use_alpha(false);
    Resizer::new().resize(&image, &mut out, &options).ok()?;
    Some(pack(out.buffer(), swap))
}

fn capture(source: Source, w: u32, h: u32, dw: u32, dh: u32) -> Buffer {
    output(|| {
        pixels(dw, dh)?;
        if dw > w || dh > h {
            return None;
        }
        capture::read(source, w, h, |src| rgb(src, w, h, dw, dh, true))
    })
}

/// Capture a window with PrintWindow(PW_RENDERFULLCONTENT) into a w x h DIB,
/// downscale to dw x dh and return packed RGB (dw*dh*3). Never reads the
/// screen: a failed PrintWindow returns null.
#[no_mangle]
pub extern "C" fn lumi_window(hwnd: HWND, w: u32, h: u32, dw: u32, dh: u32) -> Buffer {
    capture(Source::Window(hwnd), w, h, dw, dh)
}

/// BitBlt the w x h screen rectangle at (x, y) (virtual-screen coordinates),
/// downscale to dw x dh and return packed RGB.
#[no_mangle]
pub extern "C" fn lumi_screen(x: i32, y: i32, w: u32, h: u32, dw: u32, dh: u32) -> Buffer {
    capture(Source::Screen(x, y), w, h, dw, dh)
}

/// # Safety
/// src must point to len contiguous RGBX bytes (w*h*4), kept alive until return.
/// Returns packed RGB (dw*dh*3).
#[no_mangle]
pub unsafe extern "C" fn lumi_resize(
    src: *const u8,
    len: usize,
    w: u32,
    h: u32,
    dw: u32,
    dh: u32,
) -> Buffer {
    output(|| {
        if src.is_null() || len != pixels(w, h)? * 4 {
            return None;
        }
        rgb(from_raw_parts(src, len), w, h, dw, dh, false)
    })
}

/// # Safety
/// src must point to len contiguous RGBX bytes (w*h*4), kept alive until return.
/// Returns dw*dh gray bytes equal to Pillow's convert("L").resize(.., BILINEAR).
#[no_mangle]
pub unsafe extern "C" fn lumi_signature(
    src: *const u8,
    len: usize,
    w: u32,
    h: u32,
    dw: u32,
    dh: u32,
) -> Buffer {
    output(|| {
        if src.is_null() || len != pixels(w, h)? * 4 || dw == 0 || dh == 0 || dw > 1024 || dh > 1024
        {
            return None;
        }
        // Pillow can resize vertically first for tall frames or small reductions.
        // Each pass rounds to bytes, so defer those shapes to Pillow itself.
        if w < h || dw > w / 2 || dh > h / 2 {
            return None;
        }
        Some(signature::signature(
            from_raw_parts(src, len),
            w as usize,
            h as usize,
            dw as usize,
            dh as usize,
        ))
    })
}

/// # Safety
/// Inputs are two len-byte L signatures. Output points to five writable u32s:
/// changed count followed by the half-open bounds (left, top, right, bottom)
/// in signature coordinates. Returns 1 on success, 0 on bad input.
#[no_mangle]
pub unsafe extern "C" fn lumi_changes(
    a: *const u8,
    b: *const u8,
    len: usize,
    w: u32,
    h: u32,
    level: u32,
    out: *mut u32,
) -> i32 {
    catch_unwind(|| {
        if a.is_null() || b.is_null() || out.is_null() || pixels(w, h) != Some(len) || level > 255 {
            return 0;
        }
        let mut bounds = [0, w, h, 0, 0];
        let (a, b) = (from_raw_parts(a, len), from_raw_parts(b, len));
        for (y, (row1, row2)) in a
            .chunks_exact(w as usize)
            .zip(b.chunks_exact(w as usize))
            .enumerate()
        {
            for (x, (&u, &v)) in row1.iter().zip(row2).enumerate() {
                if u.abs_diff(v) as u32 >= level {
                    bounds[0] += 1;
                    bounds[1] = bounds[1].min(x as u32);
                    bounds[2] = bounds[2].min(y as u32);
                    bounds[3] = bounds[3].max(x as u32 + 1);
                    bounds[4] = y as u32 + 1;
                }
            }
        }
        out.copy_from_nonoverlapping(bounds.as_ptr(), 5);
        1
    })
    .unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn panic_becomes_an_empty_result() {
        let result = output(|| panic!("simulated processing failure"));
        assert!(result.ptr.is_null());
        assert_eq!(result.len, 0);
        unsafe { lumi_free(result) };
    }
}
