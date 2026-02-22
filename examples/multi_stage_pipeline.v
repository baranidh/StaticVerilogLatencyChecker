// multi_stage_pipeline.v
// A 4-stage pipeline with a combinational adder sub-module and separate output paths.
//
// Signal flow (clock cycles shown on register edges):
//
//  data_in ──[1]──► pipe_a ──[1]──► pipe_b ──[1]──► pipe_c ──[1]──► result_main
//                                             │
//                                            [0] (combinational pass-through)
//                                             │
//                                            ▼
//                                           result_early  (3 cycles total from data_in)
//
// Rules to verify:
//   data_in → result_main  : 4 cycles (exact)
//   data_in → pipe_a       : 1 cycle  (exact)
//   data_in → pipe_b       : 2 cycles (exact)
//   data_in → result_early : 3 cycles (exact)

module MultiStagePipeline (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] data_in,
    output reg  [15:0] result_main,
    output wire [15:0] result_early
);

    reg  [15:0] pipe_a;
    reg  [15:0] pipe_b;
    reg  [15:0] pipe_c;

    // Stage 1: data_in → pipe_a  (1 cycle)
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            pipe_a <= 16'b0;
        else
            pipe_a <= data_in;
    end

    // Stage 2: pipe_a → pipe_b  (1 cycle)
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            pipe_b <= 16'b0;
        else
            pipe_b <= pipe_a;
    end

    // Stage 3: pipe_b → pipe_c  (1 cycle)
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            pipe_c <= 16'b0;
        else
            pipe_c <= pipe_b;
    end

    // Stage 4: pipe_c → result_main  (1 cycle)
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            result_main <= 16'b0;
        else
            result_main <= pipe_c;
    end

    // Combinational tap after stage 3: pipe_c → result_early  (0 cycles)
    assign result_early = pipe_c;

endmodule
