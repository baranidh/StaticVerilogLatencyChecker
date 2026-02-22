// mac_unit.v
// Multiply-Accumulate unit using instantiated sub-modules.
//
// Structure:
//   data_a, data_b ──► Multiplier (combinational, 0 cycles)
//                        │
//                       product ──[1]──► product_reg ──► Accumulator (combinational)
//                                                         │
//                                                        acc_in ──[1]──► acc_out
//
// Latency rules:
//   data_a   → product_reg : 1 cycle (register after combinational multiply)
//   data_a   → acc_out     : 2 cycles
//   data_b   → acc_out     : 2 cycles

module Multiplier (
    input  wire [7:0]  a,
    input  wire [7:0]  b,
    output wire [15:0] product
);
    assign product = a * b;
endmodule

module Accumulator (
    input  wire [15:0] in_val,
    input  wire [15:0] acc_prev,
    output wire [15:0] out_val
);
    assign out_val = in_val + acc_prev;
endmodule

module MacUnit (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [7:0]  data_a,
    input  wire [7:0]  data_b,
    output reg  [15:0] acc_out
);
    wire [15:0] product;
    reg  [15:0] product_reg;
    wire [15:0] acc_next;

    // Combinational multiplier instance
    Multiplier u_mul (
        .a       (data_a),
        .b       (data_b),
        .product (product)
    );

    // Register the multiplier output  (1 cycle: data_a/data_b → product_reg)
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            product_reg <= 16'b0;
        else
            product_reg <= product;
    end

    // Combinational accumulator instance
    Accumulator u_acc (
        .in_val   (product_reg),
        .acc_prev (acc_out),
        .out_val  (acc_next)
    );

    // Register the accumulator output  (1 cycle: product_reg → acc_out)
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            acc_out <= 16'b0;
        else
            acc_out <= acc_next;
    end

endmodule
