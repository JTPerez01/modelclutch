import AppKit

// A three-position shifter. Keep all sizes derived from the same grid.
let directory = URL(fileURLWithPath: CommandLine.arguments[1])
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = points * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                      colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        NSGraphicsContext.current?.cgContext.scaleBy(x: CGFloat(pixels) / 100, y: CGFloat(pixels) / 100)
        let plate = NSBezierPath(roundedRect: NSRect(x: 8, y: 8, width: 84, height: 84), xRadius: 20, yRadius: 20)
        let navy = NSColor(srgbRed: 0.025, green: 0.09, blue: 0.19, alpha: 1)
        let teal = NSColor(srgbRed: 0.035, green: 0.43, blue: 0.46, alpha: 1)
        NSGradient(starting: navy, ending: teal)!.draw(in: plate, angle: 65)
        let shift = NSBezierPath()
        shift.lineCapStyle = .round
        for x: CGFloat in [30, 50, 70] {
            shift.move(to: NSPoint(x: x, y: 30))
            shift.line(to: NSPoint(x: x, y: 70))
        }
        shift.move(to: NSPoint(x: 30, y: 50))
        shift.line(to: NSPoint(x: 70, y: 50))
        shift.lineWidth = 7
        NSColor.white.withAlphaComponent(0.93).setStroke()
        shift.stroke()
        navy.setFill()
        NSBezierPath(ovalIn: NSRect(x: 56, y: 56, width: 28, height: 28)).fill()
        NSColor(srgbRed: 0.51, green: 1, blue: 0.69, alpha: 1).setFill()
        NSBezierPath(ovalIn: NSRect(x: 60, y: 60, width: 20, height: 20)).fill()
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 1 ? "" : "@2x"
        let name = "icon_\(points)x\(points)\(suffix).png"
        try bitmap.representation(using: .png, properties: [:])!.write(to: directory.appendingPathComponent(name))
    }
}
