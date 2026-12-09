// Draws the 1024 px LumaCode icon: terracotta rounded square, cream "L" in Georgia.
import AppKit
let out = CommandLine.arguments[1]
let size = 1024
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                           bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let inset: CGFloat = 100
let rect = NSRect(x: inset, y: inset, width: CGFloat(size) - 2 * inset, height: CGFloat(size) - 2 * inset)
NSColor(red: 0xC2/255, green: 0x62/255, blue: 0x3F/255, alpha: 1).setFill()
NSBezierPath(roundedRect: rect, xRadius: 185, yRadius: 185).fill()
let font = NSFont(name: "Georgia", size: 600) ?? NSFont.systemFont(ofSize: 600)
let attrs: [NSAttributedString.Key: Any] = [.font: font,
    .foregroundColor: NSColor(red: 0xF7/255, green: 0xF3/255, blue: 0xEC/255, alpha: 1)]
let s = NSAttributedString(string: "L", attributes: attrs)
let b = s.size()
s.draw(at: NSPoint(x: (CGFloat(size) - b.width) / 2, y: (CGFloat(size) - b.height) / 2 + 10))
NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
