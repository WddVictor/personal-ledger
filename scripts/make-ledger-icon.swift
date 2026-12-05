#!/usr/bin/env swift
import AppKit
import Foundation

func fail(_ message: String) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    exit(2)
}

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> NSColor {
    NSColor(
        srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
        green: CGFloat((hex >> 8) & 0xFF) / 255,
        blue: CGFloat(hex & 0xFF) / 255,
        alpha: alpha
    )
}

let arguments = CommandLine.arguments
guard arguments.count >= 2 else {
    fail("usage: make-ledger-icon.swift <output.png> [open|stop]")
}

let outputPath = arguments[1]
let variant = arguments.count >= 3 ? arguments[2] : "open"
let canvasSize: CGFloat = 1024
let image = NSImage(size: NSSize(width: canvasSize, height: canvasSize))
image.lockFocus()

guard let context = NSGraphicsContext.current?.cgContext else {
    fail("could not create drawing context")
}
context.clear(CGRect(x: 0, y: 0, width: canvasSize, height: canvasSize))
context.setAllowsAntialiasing(true)
context.setShouldAntialias(true)

let tile = CGRect(x: 72, y: 72, width: 880, height: 880)
let tilePath = CGPath(roundedRect: tile, cornerWidth: 200, cornerHeight: 200, transform: nil)

context.saveGState()
context.addPath(tilePath)
context.clip()
let top = variant == "stop" ? color(0xB85A4C) : color(0x3B806B)
let bottom = variant == "stop" ? color(0x7A2F28) : color(0x245446)
let gradient = CGGradient(
    colorsSpace: CGColorSpaceCreateDeviceRGB(),
    colors: [top.cgColor, bottom.cgColor] as CFArray,
    locations: [0, 1]
)!
context.drawLinearGradient(
    gradient,
    start: CGPoint(x: 512, y: 952),
    end: CGPoint(x: 512, y: 72),
    options: []
)
context.restoreGState()

let innerBorder = CGRect(x: 78, y: 78, width: 868, height: 868)
context.addPath(
    CGPath(roundedRect: innerBorder, cornerWidth: 194, cornerHeight: 194, transform: nil)
)
context.setStrokeColor(NSColor.white.withAlphaComponent(0.14).cgColor)
context.setLineWidth(4)
context.strokePath()

if variant == "stop" {
    let stopRect = CGRect(x: 338, y: 338, width: 348, height: 348)
    context.addPath(
        CGPath(roundedRect: stopRect, cornerWidth: 76, cornerHeight: 76, transform: nil)
    )
    context.setFillColor(NSColor.white.withAlphaComponent(0.96).cgColor)
    context.fillPath()
} else {
    let page = CGRect(x: 252, y: 226, width: 520, height: 568)
    let pagePath = CGPath(roundedRect: page, cornerWidth: 46, cornerHeight: 46, transform: nil)
    context.saveGState()
    context.setShadow(
        offset: CGSize(width: 0, height: -14),
        blur: 30,
        color: NSColor.black.withAlphaComponent(0.2).cgColor
    )
    context.addPath(pagePath)
    context.setFillColor(NSColor.white.withAlphaComponent(0.97).cgColor)
    context.fillPath()
    context.restoreGState()

    let ink = color(0x2E6B58)
    context.setStrokeColor(ink.withAlphaComponent(0.86).cgColor)
    context.setLineWidth(26)
    context.setLineCap(.round)
    let lines: [(CGFloat, CGFloat)] = [(400, 690), (500, 690), (600, 610)]
    for (y, endX) in lines {
        context.move(to: CGPoint(x: 340, y: y))
        context.addLine(to: CGPoint(x: endX, y: y))
        context.strokePath()
    }

    context.setFillColor(ink.cgColor)
    context.fillEllipse(in: CGRect(x: 606, y: 614, width: 154, height: 154))
    context.setStrokeColor(NSColor.white.cgColor)
    context.setLineWidth(24)
    context.setLineCap(.round)
    context.setLineJoin(.round)
    context.move(to: CGPoint(x: 646, y: 694))
    context.addLine(to: CGPoint(x: 678, y: 662))
    context.addLine(to: CGPoint(x: 726, y: 720))
    context.strokePath()
}

image.unlockFocus()

guard
    let tiff = image.tiffRepresentation,
    let bitmap = NSBitmapImageRep(data: tiff),
    let png = bitmap.representation(using: .png, properties: [:])
else {
    fail("could not encode icon")
}

try png.write(to: URL(fileURLWithPath: outputPath))
