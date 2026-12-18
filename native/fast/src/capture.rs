//! Per-call GDI objects. A failed PrintWindow never falls back to screen pixels.
use std::mem::{size_of, zeroed};
use std::ptr::null_mut;
use windows_sys::Win32::Foundation::HWND;
use windows_sys::Win32::Graphics::Gdi::*;
use windows_sys::Win32::Storage::Xps::PrintWindow;

pub enum Source {
    Window(HWND),
    Screen(i32, i32),
}

struct Dib {
    hwnd: HWND,
    dc: HDC,
    mem: HDC,
    bmp: HBITMAP,
    old: HGDIOBJ,
}

impl Drop for Dib {
    fn drop(&mut self) {
        unsafe {
            if !self.old.is_null() {
                SelectObject(self.mem, self.old);
            }
            if !self.mem.is_null() {
                DeleteDC(self.mem);
            }
            if !self.bmp.is_null() {
                DeleteObject(self.bmp);
            }
            if !self.dc.is_null() {
                ReleaseDC(self.hwnd, self.dc);
            }
        }
    }
}

pub fn read(
    source: Source,
    w: u32,
    h: u32,
    consume: impl FnOnce(&[u8]) -> Option<Vec<u8>>,
) -> Option<Vec<u8>> {
    let len = super::pixels(w, h)? * 4;
    unsafe {
        let (hwnd, dc) = match source {
            Source::Window(hwnd) if hwnd.is_null() => return None,
            Source::Window(hwnd) => (hwnd, GetWindowDC(hwnd)),
            Source::Screen(..) => (null_mut(), GetDC(null_mut())),
        };
        let mut dib = Dib {
            hwnd,
            dc,
            mem: null_mut(),
            bmp: null_mut(),
            old: null_mut(),
        };
        if dc.is_null() {
            return None;
        }
        dib.mem = CreateCompatibleDC(dc);
        if dib.mem.is_null() {
            return None;
        }
        let mut info: BITMAPINFO = zeroed();
        info.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as u32;
        info.bmiHeader.biWidth = w as i32;
        info.bmiHeader.biHeight = -(h as i32); // top-down BGRX, no row padding
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        let mut bits = null_mut();
        dib.bmp = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
        if dib.bmp.is_null() || bits.is_null() {
            return None;
        }
        dib.old = SelectObject(dib.mem, dib.bmp);
        if dib.old.is_null() || dib.old == (-1isize as HGDIOBJ) {
            dib.old = null_mut();
            return None;
        }
        let ok = match source {
            Source::Window(hwnd) => PrintWindow(hwnd, dib.mem, 2), // PW_RENDERFULLCONTENT
            Source::Screen(x, y) => BitBlt(dib.mem, 0, 0, w as i32, h as i32, dc, x, y, SRCCOPY),
        };
        if ok == 0 || GdiFlush() == 0 {
            return None;
        }
        // The slice cannot escape the lifetime of the selected DIB.
        consume(std::slice::from_raw_parts(bits.cast(), len))
    }
}
